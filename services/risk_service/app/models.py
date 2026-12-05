"""Risk Engine persistence model (PostgreSQL schema ``risk``).

* ``assessments``: one row per scored payment: the score, the rules that fired
  (with human-readable reasons) and the exact features the rules saw. The
  features double as training data for the Phase 3b model.
* ``payment_outcomes``: what finally happened to each payment (COMPLETED or
  DECLINED), learned from payment events. Joined with assessments it shows how
  the score relates to outcomes, and it supplies labels for training.

The engine runs in *shadow mode*: it records and publishes scores but never
holds or blocks a payment.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, Float, Index, MetaData, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from shared.events.outbox import define_outbox_table, define_processed_events_table

SCHEMA = "risk"

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(schema=SCHEMA, naming_convention=NAMING_CONVENTION)


class RiskAssessment(Base):
    __tablename__ = "assessments"
    __table_args__ = (
        CheckConstraint("level IN ('LOW', 'MEDIUM', 'HIGH')", name="level_valid"),
        CheckConstraint("score >= 0 AND score <= 1", name="score_in_range"),
        # Feature queries: an account's earlier payments, by time.
        Index("ix_assessments_actor_time", "actor_account_id", "payment_created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    payment_id: Mapped[uuid.UUID] = mapped_column(unique=True)
    event_id: Mapped[uuid.UUID]  # the payment.created event that was scored
    kind: Mapped[str] = mapped_column(String(16))
    # Whose behaviour is scored: the sender of a transfer, the receiver of a deposit.
    actor_account_id: Mapped[uuid.UUID]
    counterparty_account_id: Mapped[uuid.UUID | None]  # a transfer's recipient
    amount: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(3))
    score: Mapped[float] = mapped_column(Float)
    level: Mapped[str] = mapped_column(String(8), index=True)
    rules: Mapped[list[dict]] = mapped_column(JSONB)  # [{code, weight, detail}], strongest first
    features: Mapped[dict] = mapped_column(JSONB)
    recommendation: Mapped[str] = mapped_column(String(200))
    model_version: Mapped[str] = mapped_column(String(32))
    payment_created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


class PaymentOutcome(Base):
    __tablename__ = "payment_outcomes"

    payment_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    status: Mapped[str] = mapped_column(String(16))  # COMPLETED | DECLINED
    reason: Mapped[str | None] = mapped_column(String(32))
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


outbox = define_outbox_table(Base.metadata)
processed_events = define_processed_events_table(Base.metadata)
