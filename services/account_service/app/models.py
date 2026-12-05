"""Account Service persistence model (PostgreSQL schema ``accounts``).

Accounts hold identity and lifecycle only. There is deliberately no balance
column: balances belong to the ledger-service, which derives them from
double-entry postings. A balance column that any code path can UPDATE is how
money silently appears or disappears.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import CheckConstraint, DateTime, MetaData, String, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from shared.events.outbox import define_outbox_table

SCHEMA = "accounts"

# Deterministic constraint names, so Alembic migrations can reference them.
NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(schema=SCHEMA, naming_convention=NAMING_CONVENTION)


class AccountStatus(StrEnum):
    ACTIVE = "ACTIVE"
    FROZEN = "FROZEN"  # e.g. by the risk engine: no debits allowed
    CLOSED = "CLOSED"


class Account(Base):
    __tablename__ = "accounts"
    __table_args__ = (
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_iso4217"),
        CheckConstraint("status IN ('ACTIVE', 'FROZEN', 'CLOSED')", name="status_valid"),
        CheckConstraint("length(btrim(owner_name)) > 0", name="owner_name_not_blank"),
    )
    # Load server-generated timestamps through INSERT/UPDATE ... RETURNING.
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    owner_name: Mapped[str] = mapped_column(String(200))
    currency: Mapped[str] = mapped_column(String(3))
    status: Mapped[str] = mapped_column(
        String(16), default=AccountStatus.ACTIVE.value, server_default=AccountStatus.ACTIVE.value
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


# Events this service publishes (account.opened), committed with the account itself.
outbox = define_outbox_table(Base.metadata)
