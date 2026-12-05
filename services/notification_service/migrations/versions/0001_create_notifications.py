"""Create notifications.notifications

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

SCHEMA = "notifications"


def upgrade() -> None:
    op.create_table(
        "notifications",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("payment_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("amount", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("balance_after", sa.BigInteger(), nullable=True),
        sa.Column("message", sa.String(500), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(
            "kind IN ('PAYMENT_SENT', 'PAYMENT_RECEIVED', 'DEPOSIT_RECEIVED', 'PAYMENT_DECLINED')",
            name=op.f("ck_notifications_kind_valid"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notifications")),
        sa.UniqueConstraint("event_id", "account_id", name=op.f("uq_notifications_event_id")),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_notifications_account_id_created_at",
        "notifications",
        ["account_id", "created_at"],
        schema=SCHEMA,
    )
    op.create_index(
        op.f("ix_notifications_payment_id"), "notifications", ["payment_id"], schema=SCHEMA
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_notifications_payment_id"), table_name="notifications", schema=SCHEMA)
    op.drop_index(
        "ix_notifications_account_id_created_at", table_name="notifications", schema=SCHEMA
    )
    op.drop_table("notifications", schema=SCHEMA)
