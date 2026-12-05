"""Create accounts.accounts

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

SCHEMA = "accounts"


def upgrade() -> None:
    op.create_table(
        "accounts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("owner_name", sa.String(200), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="ACTIVE"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name=op.f("ck_accounts_currency_iso4217")),
        sa.CheckConstraint(
            "status IN ('ACTIVE', 'FROZEN', 'CLOSED')", name=op.f("ck_accounts_status_valid")
        ),
        sa.CheckConstraint(
            "length(btrim(owner_name)) > 0", name=op.f("ck_accounts_owner_name_not_blank")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounts")),
        schema=SCHEMA,
    )
    op.create_index(op.f("ix_accounts_created_at"), "accounts", ["created_at"], schema=SCHEMA)


def downgrade() -> None:
    op.drop_index(op.f("ix_accounts_created_at"), table_name="accounts", schema=SCHEMA)
    op.drop_table("accounts", schema=SCHEMA)
