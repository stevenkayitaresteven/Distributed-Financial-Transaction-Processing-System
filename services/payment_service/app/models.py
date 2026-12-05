"""Payment Service persistence model (PostgreSQL schema ``payments``).

* ``payments``: one row per accepted request, keyed by its Idempotency-Key.
  ``status`` only moves along the state machine in ``state_machine.py``.
* ``payment_status_changes``: append-only history of every status change,
  with the reason (an audit trail of every operation).
* ``outbox`` / ``processed_events``: transactional outbox and inbox.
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

SCHEMA = "payments"

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(schema=SCHEMA, naming_convention=NAMING_CONVENTION)


class PaymentStatus(StrEnum):
    PENDING = "PENDING"  # accepted; waiting for the ledger to authorize and post it
    COMPLETED = "COMPLETED"  # the ledger moved the money
    DECLINED = "DECLINED"  # refused (insufficient funds, frozen account...); no money moved


class Payment(Base):
    __tablename__ = "payments"
    __table_args__ = (
        CheckConstraint("kind IN ('TRANSFER', 'DEPOSIT')", name="kind_valid"),
        CheckConstraint("status IN ('PENDING', 'COMPLETED', 'DECLINED')", name="status_valid"),
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_iso4217"),
        CheckConstraint(
            "(kind = 'DEPOSIT') = (source_account_id IS NULL)", name="source_iff_transfer"
        ),
        CheckConstraint(
            "source_account_id IS DISTINCT FROM destination_account_id", name="distinct_accounts"
        ),
        CheckConstraint(
            "(status = 'DECLINED') = (decline_reason IS NOT NULL)",
            name="decline_reason_iff_declined",
        ),
        Index("ix_payments_source_account_id", "source_account_id"),
        Index("ix_payments_destination_account_id", "destination_account_id"),
    )
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    # UNIQUE: the same key can never create two payments, even under concurrency.
    idempotency_key: Mapped[str] = mapped_column(String(255), unique=True)
    # SHA-256 of the request: the key may only be replayed with the same request.
    request_fingerprint: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    source_account_id: Mapped[uuid.UUID | None]
    destination_account_id: Mapped[uuid.UUID]
    amount: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(3))
    description: Mapped[str | None] = mapped_column(String(140))
    decline_reason: Mapped[str | None] = mapped_column(String(32))
    decline_detail: Mapped[str | None] = mapped_column(String(500))
    ledger_transaction_id: Mapped[uuid.UUID | None]
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class PaymentStatusChange(Base):
    __tablename__ = "payment_status_changes"
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    payment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA}.payments.id"), index=True)
    from_status: Mapped[str | None] = mapped_column(String(16))  # None: the payment was created
    to_status: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str | None] = mapped_column(String(500))
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


# payment.created / completed / declined, committed with the payment change itself.
outbox = define_outbox_table(Base.metadata)
# Inbox: ledger events already applied.
processed_events = define_processed_events_table(Base.metadata)
