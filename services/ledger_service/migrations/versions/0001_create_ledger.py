"""Create the double-entry ledger, with database-enforced invariants

Revision ID: 0001
Revises:
Create Date: 2026-12-05

Besides the tables, PostgreSQL itself enforces two bookkeeping invariants, so
not even a buggy deploy or a manual SQL session can break them:

* balanced: at COMMIT, every transaction's debits equal its credits, and a
  POSTED transaction has postings while a REJECTED one has none
  (deferred constraint triggers);
* append-only: transactions and postings can never be UPDATEd, DELETEd or
  TRUNCATEd. A mistake is corrected by a new, compensating transaction
  (a refund), never by editing history.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "ledger"


def _created_at() -> sa.Column:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


def upgrade() -> None:
    op.create_table(
        "ledger_accounts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        _created_at(),
        sa.CheckConstraint(
            "currency ~ '^[A-Z]{3}$'", name=op.f("ck_ledger_accounts_currency_iso4217")
        ),
        sa.CheckConstraint(
            "kind IN ('CUSTOMER', 'SYSTEM')", name=op.f("ck_ledger_accounts_kind_valid")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ledger_accounts")),
        schema=SCHEMA,
    )

    op.create_table(
        "transactions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("payment_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("amount", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("reject_reason", sa.String(32), nullable=True),
        sa.Column("reject_detail", sa.String(500), nullable=True),
        _created_at(),
        sa.CheckConstraint(
            "kind IN ('TRANSFER', 'DEPOSIT')", name=op.f("ck_transactions_kind_valid")
        ),
        sa.CheckConstraint(
            "status IN ('POSTED', 'REJECTED')", name=op.f("ck_transactions_status_valid")
        ),
        sa.CheckConstraint("amount > 0", name=op.f("ck_transactions_amount_positive")),
        sa.CheckConstraint(
            "currency ~ '^[A-Z]{3}$'", name=op.f("ck_transactions_currency_iso4217")
        ),
        sa.CheckConstraint(
            "(status = 'REJECTED') = (reject_reason IS NOT NULL)",
            name=op.f("ck_transactions_reject_reason_iff_rejected"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_transactions")),
        sa.UniqueConstraint("payment_id", name=op.f("uq_transactions_payment_id")),
        schema=SCHEMA,
    )
    op.create_index(
        op.f("ix_transactions_created_at"), "transactions", ["created_at"], schema=SCHEMA
    )

    op.create_table(
        "postings",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("transaction_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("direction", sa.String(6), nullable=False),
        sa.Column("amount", sa.BigInteger(), nullable=False),
        sa.Column("balance_after", sa.BigInteger(), nullable=False),
        _created_at(),
        sa.CheckConstraint(
            "direction IN ('DEBIT', 'CREDIT')", name=op.f("ck_postings_direction_valid")
        ),
        sa.CheckConstraint("amount > 0", name=op.f("ck_postings_amount_positive")),
        sa.ForeignKeyConstraint(
            ["transaction_id"],
            [f"{SCHEMA}.transactions.id"],
            name=op.f("fk_postings_transaction_id_transactions"),
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            [f"{SCHEMA}.ledger_accounts.id"],
            name=op.f("fk_postings_account_id_ledger_accounts"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_postings")),
        schema=SCHEMA,
    )
    op.create_index("ix_postings_account_id_id", "postings", ["account_id", "id"], schema=SCHEMA)
    op.create_index(
        op.f("ix_postings_transaction_id"), "postings", ["transaction_id"], schema=SCHEMA
    )

    op.create_table(
        "outbox",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("stream", sa.String(100), nullable=False),
        sa.Column("event_type", sa.String(100), nullable=False),
        sa.Column("envelope", sa.Text(), nullable=False),
        _created_at(),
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
        sa.Column(
            "processed_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.PrimaryKeyConstraint("event_id", name=op.f("pk_processed_events")),
        schema=SCHEMA,
    )

    # -- invariants enforced by PostgreSQL ------------------------------------------
    # One statement per op.execute(): asyncpg runs each as a single prepared statement.
    op.execute(
        f"""
        CREATE FUNCTION {SCHEMA}.reject_ledger_mutation() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'the ledger is append-only: % on %.% is not allowed',
                TG_OP, TG_TABLE_SCHEMA, TG_TABLE_NAME
                USING ERRCODE = 'integrity_constraint_violation',
                      HINT = 'correct a mistake with a new, compensating transaction';
        END;
        $$
        """
    )
    for table in ("transactions", "postings"):
        op.execute(
            f"""
            CREATE TRIGGER {table}_append_only
                BEFORE UPDATE OR DELETE ON {SCHEMA}.{table}
                FOR EACH ROW EXECUTE FUNCTION {SCHEMA}.reject_ledger_mutation()
            """
        )
        op.execute(
            f"""
            CREATE TRIGGER {table}_no_truncate
                BEFORE TRUNCATE ON {SCHEMA}.{table}
                FOR EACH STATEMENT EXECUTE FUNCTION {SCHEMA}.reject_ledger_mutation()
            """
        )

    op.execute(
        f"""
        CREATE FUNCTION {SCHEMA}.assert_transaction_balanced() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE
            total_debits  bigint;
            total_credits bigint;
        BEGIN
            SELECT COALESCE(SUM(amount) FILTER (WHERE direction = 'DEBIT'), 0),
                   COALESCE(SUM(amount) FILTER (WHERE direction = 'CREDIT'), 0)
              INTO total_debits, total_credits
              FROM {SCHEMA}.postings
             WHERE transaction_id = NEW.transaction_id;
            IF total_debits <> total_credits THEN
                RAISE EXCEPTION 'ledger transaction % is unbalanced: debits % <> credits %',
                    NEW.transaction_id, total_debits, total_credits
                    USING ERRCODE = 'check_violation';
            END IF;
            RETURN NULL;
        END;
        $$
        """
    )
    # DEFERRED: checked at COMMIT, once every line of the transaction is written.
    op.execute(
        f"""
        CREATE CONSTRAINT TRIGGER postings_balanced
            AFTER INSERT ON {SCHEMA}.postings
            DEFERRABLE INITIALLY DEFERRED
            FOR EACH ROW EXECUTE FUNCTION {SCHEMA}.assert_transaction_balanced()
        """
    )

    op.execute(
        f"""
        CREATE FUNCTION {SCHEMA}.assert_postings_match_status() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE
            line_count integer;
        BEGIN
            SELECT count(*) INTO line_count
              FROM {SCHEMA}.postings WHERE transaction_id = NEW.id;
            IF NEW.status = 'POSTED' AND line_count < 2 THEN
                RAISE EXCEPTION 'POSTED ledger transaction % has % posting(s); at least 2 needed',
                    NEW.id, line_count USING ERRCODE = 'check_violation';
            ELSIF NEW.status = 'REJECTED' AND line_count > 0 THEN
                RAISE EXCEPTION 'REJECTED ledger transaction % must not have postings', NEW.id
                    USING ERRCODE = 'check_violation';
            END IF;
            RETURN NULL;
        END;
        $$
        """
    )
    op.execute(
        f"""
        CREATE CONSTRAINT TRIGGER transactions_postings_match_status
            AFTER INSERT ON {SCHEMA}.transactions
            DEFERRABLE INITIALLY DEFERRED
            FOR EACH ROW EXECUTE FUNCTION {SCHEMA}.assert_postings_match_status()
        """
    )


def downgrade() -> None:
    # DROP TABLE removes the tables' triggers; the functions go afterwards.
    op.drop_table("processed_events", schema=SCHEMA)
    op.drop_index("ix_outbox_unpublished", table_name="outbox", schema=SCHEMA)
    op.drop_table("outbox", schema=SCHEMA)
    op.drop_index(op.f("ix_postings_transaction_id"), table_name="postings", schema=SCHEMA)
    op.drop_index("ix_postings_account_id_id", table_name="postings", schema=SCHEMA)
    op.drop_table("postings", schema=SCHEMA)
    op.drop_index(op.f("ix_transactions_created_at"), table_name="transactions", schema=SCHEMA)
    op.drop_table("transactions", schema=SCHEMA)
    op.drop_table("ledger_accounts", schema=SCHEMA)
    for function in (
        "assert_postings_match_status",
        "assert_transaction_balanced",
        "reject_ledger_mutation",
    ):
        op.execute(f"DROP FUNCTION {SCHEMA}.{function}()")
