"""Ledger Service persistence model (PostgreSQL schema ``ledger``).

An append-only, double-entry book of record:

* ``ledger_accounts``: one per customer account, plus *system* accounts such as
  the external-funding account that deposits are drawn from, plus (Phase 4)
  *external* accounts mirroring balances held at an exchange.
* ``transactions``: one row per payment the ledger has decided on. POSTED means
  money moved; REJECTED means it was declined (e.g. insufficient funds) and
  no money moved. Both are kept: every decision is on record. Exchange
  activity is posted too: one transaction per asset it moved, identified by a
  unique ``reference`` instead of a payment ID.
* ``postings``: the lines of a POSTED transaction. A posting takes ``amount``
  out of (DEBIT) or puts it into (CREDIT) one account, and records that
  account's balance after it.

Invariants the database itself enforces (migration 0001):

* every transaction's debits equal its credits;
* transactions and postings are never updated or deleted.

There is no mutable balance column. An account's balance is the
``balance_after`` of its newest posting, which always equals
SUM(credits) - SUM(debits) over all of its postings. ``GET /v1/ledger/trial-balance``
recomputes both and reports any difference.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    MetaData,
    String,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from shared.events.outbox import define_outbox_table, define_processed_events_table
from shared.schemas.money import UNIT_CODE_PATTERN

SCHEMA = "ledger"

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(schema=SCHEMA, naming_convention=NAMING_CONVENTION)


class LedgerAccountKind(StrEnum):
    CUSTOMER = "CUSTOMER"  # mirrors an account-service account; can never go below zero
    SYSTEM = "SYSTEM"  # the institution's own books (e.g. external funding); may go negative
    # Mirrors a balance held at an outside institution (an exchange wallet). It
    # records what the outside reports, so it is never declined; reconciliation
    # compares it with the outside's own figure.
    EXTERNAL = "EXTERNAL"


class TransactionStatus(StrEnum):
    POSTED = "POSTED"
    REJECTED = "REJECTED"


class TransactionKind(StrEnum):
    TRANSFER = "TRANSFER"
    DEPOSIT = "DEPOSIT"
    # Phase 4: one transaction per asset an exchange activity moved.
    EXCHANGE_OPENING = "EXCHANGE_OPENING"
    EXCHANGE_DEPOSIT = "EXCHANGE_DEPOSIT"
    EXCHANGE_WITHDRAWAL = "EXCHANGE_WITHDRAWAL"
    EXCHANGE_TRADE = "EXCHANGE_TRADE"
    EXCHANGE_FEE = "EXCHANGE_FEE"


TRANSACTION_KINDS_SQL = ", ".join(f"'{kind.value}'" for kind in TransactionKind)
UNIT_CODE_CHECK = f"currency ~ '{UNIT_CODE_PATTERN}'"


def funding_account_id(currency: str) -> uuid.UUID:
    """The system account that deposits in ``currency`` are drawn from (stable across restarts).

    Its balance is minus the total money that entered the system in that
    currency. Settlement reconciles exactly that figure against the bank.
    """
    return uuid.uuid5(uuid.NAMESPACE_URL, f"dfps:ledger:system:external-funding:{currency}")


class LedgerAccount(Base):
    __tablename__ = "ledger_accounts"
    __table_args__ = (
        CheckConstraint(UNIT_CODE_CHECK, name="currency_unit_code"),
        CheckConstraint("kind IN ('CUSTOMER', 'SYSTEM', 'EXTERNAL')", name="kind_valid"),
    )

    # Same ID as the account in account-service (for CUSTOMER accounts).
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))
    # An ISO currency, or an exchange asset such as BTC or USDT (Phase 4).
    currency: Mapped[str] = mapped_column(String(16))
    # A name for accounts that have no account-service record (system, external).
    label: Mapped[str | None] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class LedgerTransaction(Base):
    __tablename__ = "transactions"
    __table_args__ = (
        CheckConstraint(f"kind IN ({TRANSACTION_KINDS_SQL})", name="kind_valid"),
        CheckConstraint("status IN ('POSTED', 'REJECTED')", name="status_valid"),
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint(UNIT_CODE_CHECK, name="currency_unit_code"),
        CheckConstraint(
            "(status = 'REJECTED') = (reject_reason IS NOT NULL)",
            name="reject_reason_iff_rejected",
        ),
        # A payment's transaction has a payment_id; an exchange leg has a reference.
        CheckConstraint(
            "(payment_id IS NULL) <> (reference IS NULL)", name="payment_id_xor_reference"
        ),
    )
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    # UNIQUE: a payment can be decided at most once, whatever happens upstream.
    payment_id: Mapped[uuid.UUID | None] = mapped_column(unique=True)
    # UNIQUE: an exchange record's leg is posted at most once, however often it is sent.
    reference: Mapped[str | None] = mapped_column(String(200), unique=True)
    kind: Mapped[str] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(16))
    amount: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(16))
    reject_reason: Mapped[str | None] = mapped_column(String(32))
    reject_detail: Mapped[str | None] = mapped_column(String(500))
    description: Mapped[str | None] = mapped_column(String(300))
    # When it happened at the exchange (created_at is when the ledger recorded it).
    occurred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


class Posting(Base):
    __tablename__ = "postings"
    __table_args__ = (
        CheckConstraint("direction IN ('DEBIT', 'CREDIT')", name="direction_valid"),
        CheckConstraint("amount > 0", name="amount_positive"),
        # Newest posting per account (= current balance) and account statements.
        Index("ix_postings_account_id_id", "account_id", "id"),
    )
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012

    # Strictly increasing: per account it orders postings, since each account
    # is locked while its postings are written.
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    transaction_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(f"{SCHEMA}.transactions.id"), index=True
    )
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA}.ledger_accounts.id"))
    direction: Mapped[str] = mapped_column(String(6))
    amount: Mapped[int] = mapped_column(BigInteger)
    balance_after: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ledger.transaction.posted / rejected events, committed with the postings themselves.
outbox = define_outbox_table(Base.metadata)
# Inbox: payment.created events already applied (exactly-once effects).
processed_events = define_processed_events_table(Base.metadata)
