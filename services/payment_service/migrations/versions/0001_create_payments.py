"""Create payments, their status history, outbox and inbox

Revision ID: 0001
Revises:
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "payments"


def _now(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


def upgrade() -> None:
    op.create_table(
        "payments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("idempotency_key", sa.String(255), nullable=False),
        sa.Column("request_fingerprint", sa.String(64), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("source_account_id", sa.Uuid(), nullable=True),
        sa.Column("destination_account_id", sa.Uuid(), nullable=False),
        sa.Column("amount", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("description", sa.String(140), nullable=True),
        sa.Column("decline_reason", sa.String(32), nullable=True),
        sa.Column("decline_detail", sa.String(500), nullable=True),
        sa.Column("ledger_transaction_id", sa.Uuid(), nullable=True),
        _now("created_at"),
        _now("updated_at"),
        sa.CheckConstraint("kind IN ('TRANSFER', 'DEPOSIT')", name=op.f("ck_payments_kind_valid")),
        sa.CheckConstraint(
            "status IN ('PENDING', 'COMPLETED', 'DECLINED')", name=op.f("ck_payments_status_valid")
        ),
        sa.CheckConstraint("amount > 0", name=op.f("ck_payments_amount_positive")),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name=op.f("ck_payments_currency_iso4217")),
        sa.CheckConstraint(
            "(kind = 'DEPOSIT') = (source_account_id IS NULL)",
            name=op.f("ck_payments_source_iff_transfer"),
        ),
        sa.CheckConstraint(
            "source_account_id IS DISTINCT FROM destination_account_id",
            name=op.f("ck_payments_distinct_accounts"),
        ),
        sa.CheckConstraint(
            "(status = 'DECLINED') = (decline_reason IS NOT NULL)",
            name=op.f("ck_payments_decline_reason_iff_declined"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payments")),
        sa.UniqueConstraint("idempotency_key", name=op.f("uq_payments_idempotency_key")),
        schema=SCHEMA,
    )
    op.create_index(op.f("ix_payments_created_at"), "payments", ["created_at"], schema=SCHEMA)
    op.create_index(
        "ix_payments_source_account_id", "payments", ["source_account_id"], schema=SCHEMA
    )
    op.create_index(
        "ix_payments_destination_account_id", "payments", ["destination_account_id"], schema=SCHEMA
    )

    op.create_table(
        "payment_status_changes",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("payment_id", sa.Uuid(), nullable=False),
        sa.Column("from_status", sa.String(16), nullable=True),
        sa.Column("to_status", sa.String(16), nullable=False),
        sa.Column("reason", sa.String(500), nullable=True),
        _now("occurred_at"),
        sa.ForeignKeyConstraint(
            ["payment_id"],
            [f"{SCHEMA}.payments.id"],
            name=op.f("fk_payment_status_changes_payment_id_payments"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payment_status_changes")),
        schema=SCHEMA,
    )
    op.create_index(
        op.f("ix_payment_status_changes_payment_id"),
        "payment_status_changes",
        ["payment_id"],
        schema=SCHEMA,
    )

    op.create_table(
        "outbox",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("stream", sa.String(100), nullable=False),
        sa.Column("event_type", sa.String(100), nullable=False),
        sa.Column("envelope", sa.Text(), nullable=False),
        _now("created_at"),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_outbox")),
        sa.UniqueConstraint("event_id", name=op.f("uq_outbox_event_id")),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_outbox_unpublished",
        "outbox",
        ["id"],
        schema=SCHEMA,
        postgresql_where=sa.text("published_at IS NULL"),
    )

    op.create_table(
        "processed_events",
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("event_type", sa.String(100), nullable=False),
        _now("processed_at"),
        sa.PrimaryKeyConstraint("event_id", name=op.f("pk_processed_events")),
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_table("processed_events", schema=SCHEMA)
    op.drop_index("ix_outbox_unpublished", table_name="outbox", schema=SCHEMA)
    op.drop_table("outbox", schema=SCHEMA)
    op.drop_index(
        op.f("ix_payment_status_changes_payment_id"),
        table_name="payment_status_changes",
        schema=SCHEMA,
    )
    op.drop_table("payment_status_changes", schema=SCHEMA)
    op.drop_index("ix_payments_destination_account_id", table_name="payments", schema=SCHEMA)
    op.drop_index("ix_payments_source_account_id", table_name="payments", schema=SCHEMA)
    op.drop_index(op.f("ix_payments_created_at"), table_name="payments", schema=SCHEMA)
    op.drop_table("payments", schema=SCHEMA)
