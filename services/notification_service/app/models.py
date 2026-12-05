"""Notification Service persistence model (PostgreSQL schema ``notifications``).

One row per (event, account) notified. UNIQUE (event_id, account_id) makes
handling idempotent: a redelivered event inserts nothing new, so nobody is
notified twice.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Index,
    MetaData,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from shared.events.outbox import define_outbox_table

SCHEMA = "notifications"

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(schema=SCHEMA, naming_convention=NAMING_CONVENTION)


class NotificationKind(StrEnum):
    PAYMENT_SENT = "PAYMENT_SENT"
    PAYMENT_RECEIVED = "PAYMENT_RECEIVED"
    DEPOSIT_RECEIVED = "DEPOSIT_RECEIVED"
    PAYMENT_DECLINED = "PAYMENT_DECLINED"


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (
        UniqueConstraint("event_id", "account_id"),  # one notification per account per event
        CheckConstraint(
            "kind IN ('PAYMENT_SENT', 'PAYMENT_RECEIVED', 'DEPOSIT_RECEIVED', 'PAYMENT_DECLINED')",
            name="kind_valid",
        ),
        Index("ix_notifications_account_id_created_at", "account_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    event_id: Mapped[uuid.UUID]
    payment_id: Mapped[uuid.UUID] = mapped_column(index=True)
    account_id: Mapped[uuid.UUID]
    kind: Mapped[str] = mapped_column(String(24))
    amount: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(3))
    balance_after: Mapped[int | None] = mapped_column(BigInteger)
    message: Mapped[str] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# notification.sent events, published to dfps.notifications (migration 0002).
outbox = define_outbox_table(Base.metadata)
