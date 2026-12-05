"""Create exchange connections, balances, history, sync and reconciliation runs, outbox, inbox

Revision ID: 0001
Revises:
Create Date: 2026-12-05

``balance_snapshots`` is append-only, enforced by a trigger: it is the record
of what Binance reported, and evidence is never edited.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "exchange"
LEDGER_STATUS_CHECK = (
    "ledger_status IN ('IN_OPENING', 'WAITING', 'NO_EFFECT', 'QUEUED', 'POSTED', 'UNREPRESENTABLE')"
)


def upgrade() -> None:
    op.create_table(
        "connections",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("venue", sa.String(length=16), nullable=False),
        sa.Column("environment", sa.String(length=16), nullable=False),
        sa.Column("key_fingerprint", sa.String(length=16), nullable=False),
        sa.Column("label", sa.String(length=60), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("status_detail", sa.String(length=500), nullable=False),
        sa.Column("key_permissions", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("opening_status", sa.String(length=16), nullable=False),
        sa.Column("opening_cutoff", sa.DateTime(timezone=True), nullable=True),
        sa.Column("opening_taken_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("opening_movements", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("unmirrored_assets", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("last_sync_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_history_sync_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "environment IN ('testnet', 'live')", name=op.f("ck_connections_environment_valid")
        ),
        sa.CheckConstraint(
            "opening_status IN ('NOT_TAKEN', 'QUEUED', 'POSTED', 'EMPTY')",
            name=op.f("ck_connections_opening_status_valid"),
        ),
        sa.CheckConstraint(
            "status IN ('PENDING', 'ACTIVE', 'BLOCKED', 'ERROR', 'RETIRED')",
            name=op.f("ck_connections_status_valid"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_connections")),
        schema=SCHEMA,
    )
    op.create_index(
        "uq_connections_active_key",
        "connections",
        ["venue", "environment", "key_fingerprint"],
        unique=True,
        schema=SCHEMA,
        postgresql_where=sa.text("status <> 'RETIRED'"),
    )
    op.create_table(
        "outbox",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("stream", sa.String(length=100), nullable=False),
        sa.Column("event_type", sa.String(length=100), nullable=False),
        sa.Column("envelope", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_outbox")),
        sa.UniqueConstraint("event_id", name=op.f("uq_outbox_event_id")),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_outbox_unpublished",
        "outbox",
        ["id"],
        unique=False,
        schema=SCHEMA,
        postgresql_where=sa.text("published_at IS NULL"),
    )
    op.create_table(
        "processed_events",
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("event_type", sa.String(length=100), nullable=False),
        sa.Column(
            "processed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("event_id", name=op.f("pk_processed_events")),
        schema=SCHEMA,
    )
    op.create_table(
        "balance_snapshots",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("asset", sa.String(length=16), nullable=False),
        sa.Column("free", sa.Numeric(precision=38, scale=18), nullable=False),
        sa.Column("locked", sa.Numeric(precision=38, scale=18), nullable=False),
        sa.Column("exchange_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "taken_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["connection_id"],
            ["exchange.connections.id"],
            name=op.f("fk_balance_snapshots_connection_id_connections"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_balance_snapshots")),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_balance_snapshots_history",
        "balance_snapshots",
        ["connection_id", "asset", "id"],
        unique=False,
        schema=SCHEMA,
    )
    op.create_table(
        "balances",
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("asset", sa.String(length=16), nullable=False),
        sa.Column("free", sa.Numeric(precision=38, scale=18), nullable=False),
        sa.Column("locked", sa.Numeric(precision=38, scale=18), nullable=False),
        sa.Column("exchange_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["connection_id"],
            ["exchange.connections.id"],
            name=op.f("fk_balances_connection_id_connections"),
        ),
        sa.PrimaryKeyConstraint("connection_id", "asset", name=op.f("pk_balances")),
        schema=SCHEMA,
    )
    op.create_table(
        "deposits",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("external_id", sa.String(length=64), nullable=False),
        sa.Column("coin", sa.String(length=16), nullable=False),
        sa.Column("network", sa.String(length=32), nullable=False),
        sa.Column("amount", sa.Numeric(precision=38, scale=18), nullable=False),
        sa.Column("status_code", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("tx_id", sa.String(length=160), nullable=False),
        sa.Column("inserted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("in_opening", sa.Boolean(), nullable=False),
        sa.Column("ledger_status", sa.String(length=16), nullable=False),
        sa.Column("reference", sa.String(length=160), nullable=True),
        sa.Column("movements", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("ledger_detail", sa.String(length=300), nullable=True),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            LEDGER_STATUS_CHECK,
            name=op.f("ck_deposits_ledger_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["connection_id"],
            ["exchange.connections.id"],
            name=op.f("fk_deposits_connection_id_connections"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_deposits")),
        sa.UniqueConstraint("connection_id", "external_id", name="uq_deposits_identity"),
        sa.UniqueConstraint("reference", name=op.f("uq_deposits_reference")),
        schema=SCHEMA,
    )
    op.create_table(
        "reconciliation_runs",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("assets_checked", sa.Integer(), nullable=False),
        sa.Column("mismatched_assets", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("lines", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("binance_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("checks", sa.Integer(), nullable=False),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('MATCHED', 'CHECKING', 'MISMATCH')",
            name=op.f("ck_reconciliation_runs_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["connection_id"],
            ["exchange.connections.id"],
            name=op.f("fk_reconciliation_runs_connection_id_connections"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_reconciliation_runs")),
        schema=SCHEMA,
    )
    op.create_index(
        op.f("ix_reconciliation_runs_created_at"),
        "reconciliation_runs",
        ["created_at"],
        unique=False,
        schema=SCHEMA,
    )
    op.create_index(
        "ix_reconciliation_runs_recent",
        "reconciliation_runs",
        ["connection_id", "id"],
        unique=False,
        schema=SCHEMA,
    )
    op.create_table(
        "sync_cursors",
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("value", sa.BigInteger(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["connection_id"],
            ["exchange.connections.id"],
            name=op.f("fk_sync_cursors_connection_id_connections"),
        ),
        sa.PrimaryKeyConstraint("connection_id", "name", name=op.f("pk_sync_cursors")),
        schema=SCHEMA,
    )
    op.create_table(
        "sync_runs",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("trigger", sa.String(length=64), nullable=False),
        sa.Column("outcome", sa.String(length=16), nullable=False),
        sa.Column("detail", sa.String(length=500), nullable=False),
        sa.Column("new_trades", sa.Integer(), nullable=False),
        sa.Column("new_deposits", sa.Integer(), nullable=False),
        sa.Column("new_withdrawals", sa.Integer(), nullable=False),
        sa.Column("events_queued", sa.Integer(), nullable=False),
        sa.Column("used_weight_1m", sa.Integer(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["connection_id"],
            ["exchange.connections.id"],
            name=op.f("fk_sync_runs_connection_id_connections"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sync_runs")),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_sync_runs_recent", "sync_runs", ["connection_id", "id"], unique=False, schema=SCHEMA
    )
    op.create_table(
        "trades",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("symbol", sa.String(length=20), nullable=False),
        sa.Column("trade_id", sa.BigInteger(), nullable=False),
        sa.Column("order_id", sa.BigInteger(), nullable=False),
        sa.Column("side", sa.String(length=4), nullable=False),
        sa.Column("base_asset", sa.String(length=16), nullable=False),
        sa.Column("quote_asset", sa.String(length=16), nullable=False),
        sa.Column("price", sa.Numeric(precision=38, scale=18), nullable=False),
        sa.Column("qty", sa.Numeric(precision=38, scale=18), nullable=False),
        sa.Column("quote_qty", sa.Numeric(precision=38, scale=18), nullable=False),
        sa.Column("commission", sa.Numeric(precision=38, scale=18), nullable=False),
        sa.Column("commission_asset", sa.String(length=16), nullable=False),
        sa.Column("is_maker", sa.Boolean(), nullable=False),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ledger_status", sa.String(length=16), nullable=False),
        sa.Column("reference", sa.String(length=160), nullable=True),
        sa.Column("movements", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("ledger_detail", sa.String(length=300), nullable=True),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            LEDGER_STATUS_CHECK,
            name=op.f("ck_trades_ledger_status_valid"),
        ),
        sa.CheckConstraint("side IN ('BUY', 'SELL')", name=op.f("ck_trades_side_valid")),
        sa.ForeignKeyConstraint(
            ["connection_id"],
            ["exchange.connections.id"],
            name=op.f("fk_trades_connection_id_connections"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_trades")),
        sa.UniqueConstraint(
            "connection_id", "symbol", "trade_id", "side", name="uq_trades_identity"
        ),
        sa.UniqueConstraint("reference", name=op.f("uq_trades_reference")),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_trades_executed",
        "trades",
        ["connection_id", "executed_at"],
        unique=False,
        schema=SCHEMA,
    )
    op.create_table(
        "withdrawals",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("external_id", sa.String(length=64), nullable=False),
        sa.Column("coin", sa.String(length=16), nullable=False),
        sa.Column("network", sa.String(length=32), nullable=False),
        sa.Column("amount", sa.Numeric(precision=38, scale=18), nullable=False),
        sa.Column("fee", sa.Numeric(precision=38, scale=18), nullable=False),
        sa.Column("status_code", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("tx_id", sa.String(length=160), nullable=False),
        sa.Column("applied_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("in_opening", sa.Boolean(), nullable=False),
        sa.Column("ledger_status", sa.String(length=16), nullable=False),
        sa.Column("reference", sa.String(length=160), nullable=True),
        sa.Column("movements", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("ledger_detail", sa.String(length=300), nullable=True),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            LEDGER_STATUS_CHECK,
            name=op.f("ck_withdrawals_ledger_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["connection_id"],
            ["exchange.connections.id"],
            name=op.f("fk_withdrawals_connection_id_connections"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_withdrawals")),
        sa.UniqueConstraint("connection_id", "external_id", name="uq_withdrawals_identity"),
        sa.UniqueConstraint("reference", name=op.f("uq_withdrawals_reference")),
        schema=SCHEMA,
    )

    op.execute(
        f"""
        CREATE FUNCTION {SCHEMA}.reject_snapshot_mutation() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'balance snapshots are append-only: % is not allowed', TG_OP
                USING ERRCODE = 'restrict_violation';
        END;
        $$
        """
    )
    op.execute(
        f"""
        CREATE TRIGGER balance_snapshots_append_only
            BEFORE UPDATE OR DELETE ON {SCHEMA}.balance_snapshots
            FOR EACH ROW EXECUTE FUNCTION {SCHEMA}.reject_snapshot_mutation()
        """
    )


def downgrade() -> None:
    op.execute(f"DROP TRIGGER balance_snapshots_append_only ON {SCHEMA}.balance_snapshots")
    op.execute(f"DROP FUNCTION {SCHEMA}.reject_snapshot_mutation()")
    op.drop_table("withdrawals", schema=SCHEMA)
    op.drop_index("ix_trades_executed", table_name="trades", schema=SCHEMA)
    op.drop_table("trades", schema=SCHEMA)
    op.drop_index("ix_sync_runs_recent", table_name="sync_runs", schema=SCHEMA)
    op.drop_table("sync_runs", schema=SCHEMA)
    op.drop_table("sync_cursors", schema=SCHEMA)
    op.drop_index("ix_reconciliation_runs_recent", table_name="reconciliation_runs", schema=SCHEMA)
    op.drop_index(
        op.f("ix_reconciliation_runs_created_at"), table_name="reconciliation_runs", schema=SCHEMA
    )
    op.drop_table("reconciliation_runs", schema=SCHEMA)
    op.drop_table("deposits", schema=SCHEMA)
    op.drop_table("balances", schema=SCHEMA)
    op.drop_index("ix_balance_snapshots_history", table_name="balance_snapshots", schema=SCHEMA)
    op.drop_table("balance_snapshots", schema=SCHEMA)
    op.drop_table("processed_events", schema=SCHEMA)
    op.drop_index(
        "ix_outbox_unpublished",
        table_name="outbox",
        schema=SCHEMA,
        postgresql_where=sa.text("published_at IS NULL"),
    )
    op.drop_table("outbox", schema=SCHEMA)
    op.drop_index(
        "uq_connections_active_key",
        table_name="connections",
        schema=SCHEMA,
        postgresql_where=sa.text("status <> 'RETIRED'"),
    )
    op.drop_table("connections", schema=SCHEMA)
