"""Exchange-service persistence model (PostgreSQL schema ``exchange``).

What Binance reported, kept as evidence, and how far each record has got into
the ledger:

* ``connections``: one per (environment, API key). Its ID names the ledger
  accounts that mirror it. Holds the key's fingerprint, never the key.
* ``balances``: the Spot wallet as last reported; ``balance_snapshots`` keeps
  every change (append-only), so any past balance can be shown again.
* ``trades``, ``deposits``, ``withdrawals``: Binance's records, unique per
  connection, each with a ``ledger_status``.
* ``sync_runs`` and ``reconciliation_runs``: what each sync fetched, and what
  each comparison of ledger and Binance found.

Amounts are ``NUMERIC`` exactly as Binance reported them; the minor-unit
integers sent to the ledger are derived from them.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    MetaData,
    Numeric,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from shared.events.outbox import define_outbox_table, define_processed_events_table
from shared.utilities.audit_chain import audit_log_table

SCHEMA = "exchange"

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

# Binance amounts have at most 8 decimals; 18 leaves room for any asset.
Quantity = Numeric(38, 18)


class Base(DeclarativeBase):
    metadata = MetaData(schema=SCHEMA, naming_convention=NAMING_CONVENTION)


class ConnectionStatus(StrEnum):
    PENDING = "PENDING"  # created, never synced successfully
    ACTIVE = "ACTIVE"  # syncing
    BLOCKED = "BLOCKED"  # the key can do more than read (live): nothing is synced
    ERROR = "ERROR"  # the last sync failed (bad key, Binance down...); retried
    RETIRED = "RETIRED"  # replaced by a new baseline; kept for history


class OpeningStatus(StrEnum):
    NOT_TAKEN = "NOT_TAKEN"
    QUEUED = "QUEUED"  # sent to the ledger
    POSTED = "POSTED"
    EMPTY = "EMPTY"  # the wallet was empty: nothing to post


class LedgerStatus(StrEnum):
    """How far a Binance record has got into the ledger."""

    IN_OPENING = "IN_OPENING"  # already part of the opening balance
    WAITING = "WAITING"  # will be posted when it completes (pending deposit...)
    NO_EFFECT = "NO_EFFECT"  # never changes the balance (rejected, cancelled...)
    QUEUED = "QUEUED"  # its event is in the outbox, on its way to the ledger
    POSTED = "POSTED"  # the ledger confirmed it
    UNREPRESENTABLE = "UNREPRESENTABLE"  # an amount does not fit the asset's units


class ReconciliationStatus(StrEnum):
    MATCHED = "MATCHED"
    CHECKING = "CHECKING"  # a first difference: often activity in flight; checked again
    MISMATCH = "MISMATCH"  # the difference persisted: something is not mirrored


def _enum_check(column: str, enum: type[StrEnum]) -> str:
    return f"{column} IN ({', '.join(repr(member.value) for member in enum)})"


class Connection(Base):
    __tablename__ = "connections"
    __table_args__ = (
        CheckConstraint(_enum_check("status", ConnectionStatus), name="status_valid"),
        CheckConstraint(_enum_check("opening_status", OpeningStatus), name="opening_status_valid"),
        CheckConstraint("environment IN ('testnet', 'live')", name="environment_valid"),
        # One live connection per key and environment; retired ones stay as history.
        Index(
            "uq_connections_active_key",
            "venue",
            "environment",
            "key_fingerprint",
            unique=True,
            postgresql_where=text("status <> 'RETIRED'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    venue: Mapped[str] = mapped_column(String(16))
    environment: Mapped[str] = mapped_column(String(16))
    key_fingerprint: Mapped[str] = mapped_column(String(16))
    label: Mapped[str] = mapped_column(String(60))
    status: Mapped[str] = mapped_column(String(16))
    status_detail: Mapped[str] = mapped_column(String(500), default="")
    # What the key may do, as Binance reported it (apiRestrictions on live).
    key_permissions: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    opening_status: Mapped[str] = mapped_column(String(16), default=OpeningStatus.NOT_TAKEN.value)
    # Binance's updateTime of the opening snapshot: trades after it are posted.
    opening_cutoff: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    opening_taken_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The movements of the opening balance as sent to the ledger: [{asset, amount, role}]
    opening_movements: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    # Assets held but not mirrored (amount too large or too precise): [{asset, reason}]
    unmirrored_assets: Mapped[list[dict[str, str]]] = mapped_column(JSONB, default=list)
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_history_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Balance(Base):
    __tablename__ = "balances"

    connection_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(f"{SCHEMA}.connections.id"), primary_key=True
    )
    asset: Mapped[str] = mapped_column(String(16), primary_key=True)
    free: Mapped[Decimal] = mapped_column(Quantity)
    locked: Mapped[Decimal] = mapped_column(Quantity)
    exchange_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class BalanceSnapshot(Base):
    """Append-only: one row each time an asset's reported balance changed."""

    __tablename__ = "balance_snapshots"
    __table_args__ = (Index("ix_balance_snapshots_history", "connection_id", "asset", "id"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    connection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA}.connections.id"))
    asset: Mapped[str] = mapped_column(String(16))
    free: Mapped[Decimal] = mapped_column(Quantity)
    locked: Mapped[Decimal] = mapped_column(Quantity)
    exchange_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    taken_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class _LedgerTracked:
    ledger_status: Mapped[str] = mapped_column(String(16))
    # Set once queued: the reference the ledger posts it under, and the signed
    # movements (minor units) sent with it: [{asset, amount, role}].
    reference: Mapped[str | None] = mapped_column(String(160), unique=True)
    movements: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    ledger_detail: Mapped[str | None] = mapped_column(String(300))
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Trade(_LedgerTracked, Base):
    __tablename__ = "trades"
    __table_args__ = (
        # Side too: a self-trade is reported once per side, with the same ID.
        UniqueConstraint("connection_id", "symbol", "trade_id", "side", name="uq_trades_identity"),
        CheckConstraint("side IN ('BUY', 'SELL')", name="side_valid"),
        CheckConstraint(_enum_check("ledger_status", LedgerStatus), name="ledger_status_valid"),
        Index("ix_trades_executed", "connection_id", "executed_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    connection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA}.connections.id"))
    symbol: Mapped[str] = mapped_column(String(20))
    trade_id: Mapped[int] = mapped_column(BigInteger)
    order_id: Mapped[int] = mapped_column(BigInteger)
    side: Mapped[str] = mapped_column(String(4))
    base_asset: Mapped[str] = mapped_column(String(16))
    quote_asset: Mapped[str] = mapped_column(String(16))
    price: Mapped[Decimal] = mapped_column(Quantity)
    qty: Mapped[Decimal] = mapped_column(Quantity)
    quote_qty: Mapped[Decimal] = mapped_column(Quantity)
    commission: Mapped[Decimal] = mapped_column(Quantity)
    commission_asset: Mapped[str] = mapped_column(String(16))
    is_maker: Mapped[bool] = mapped_column(Boolean)
    executed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Deposit(_LedgerTracked, Base):
    __tablename__ = "deposits"
    __table_args__ = (
        UniqueConstraint("connection_id", "external_id", name="uq_deposits_identity"),
        CheckConstraint(_enum_check("ledger_status", LedgerStatus), name="ledger_status_valid"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    connection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA}.connections.id"))
    external_id: Mapped[str] = mapped_column(String(64))
    coin: Mapped[str] = mapped_column(String(16))
    network: Mapped[str] = mapped_column(String(32))
    amount: Mapped[Decimal] = mapped_column(Quantity)
    status_code: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16))
    tx_id: Mapped[str] = mapped_column(String(160))
    inserted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Seen as credited when the opening snapshot was taken: part of it.
    in_opening: Mapped[bool] = mapped_column(Boolean, default=False)


class Withdrawal(_LedgerTracked, Base):
    __tablename__ = "withdrawals"
    __table_args__ = (
        UniqueConstraint("connection_id", "external_id", name="uq_withdrawals_identity"),
        CheckConstraint(_enum_check("ledger_status", LedgerStatus), name="ledger_status_valid"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    connection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA}.connections.id"))
    external_id: Mapped[str] = mapped_column(String(64))
    coin: Mapped[str] = mapped_column(String(16))
    network: Mapped[str] = mapped_column(String(32))
    amount: Mapped[Decimal] = mapped_column(Quantity)
    fee: Mapped[Decimal] = mapped_column(Quantity)
    status_code: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16))
    tx_id: Mapped[str] = mapped_column(String(160))
    applied_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Already applied (balance reduced) when the opening snapshot was taken.
    in_opening: Mapped[bool] = mapped_column(Boolean, default=False)


class SyncCursor(Base):
    """Where the next incremental fetch starts, e.g. ``trades:BTCUSDT`` -> last trade ID."""

    __tablename__ = "sync_cursors"

    connection_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(f"{SCHEMA}.connections.id"), primary_key=True
    )
    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[int] = mapped_column(BigInteger)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class SyncRun(Base):
    __tablename__ = "sync_runs"
    __table_args__ = (Index("ix_sync_runs_recent", "connection_id", "id"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    connection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA}.connections.id"))
    trigger: Mapped[str] = mapped_column(String(64))
    outcome: Mapped[str] = mapped_column(String(16))  # OK, BLOCKED, ERROR, RATE_LIMITED
    detail: Mapped[str] = mapped_column(String(500), default="")
    new_trades: Mapped[int] = mapped_column(Integer, default=0)
    new_deposits: Mapped[int] = mapped_column(Integer, default=0)
    new_withdrawals: Mapped[int] = mapped_column(Integer, default=0)
    events_queued: Mapped[int] = mapped_column(Integer, default=0)
    used_weight_1m: Mapped[int | None] = mapped_column(Integer)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ReconciliationRun(Base):
    __tablename__ = "reconciliation_runs"
    __table_args__ = (
        CheckConstraint(_enum_check("status", ReconciliationStatus), name="status_valid"),
        Index("ix_reconciliation_runs_recent", "connection_id", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    connection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA}.connections.id"))
    status: Mapped[str] = mapped_column(String(16))
    assets_checked: Mapped[int] = mapped_column(Integer)
    mismatched_assets: Mapped[list[str]] = mapped_column(JSONB, default=list)
    # One line per asset: binance, ledger, in flight, difference (minor units).
    lines: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    # When the Binance snapshot compared was fetched (the first one that gave this result).
    binance_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # A run is stored only when its result changes; repeats just count here.
    checks: Mapped[int] = mapped_column(Integer, default=1)
    last_checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


# exchange.* events, committed with the records they describe.
outbox = define_outbox_table(Base.metadata)
# Inbox: ledger.external.posted replies already applied.
processed_events = define_processed_events_table(Base.metadata)
# What the mirror did, as a hash chain (services/exchange_service/app/audit.py).
audit_log = audit_log_table(Base.metadata)
