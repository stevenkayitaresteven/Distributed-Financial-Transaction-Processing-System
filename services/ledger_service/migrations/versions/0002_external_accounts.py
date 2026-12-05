"""Mirror exchange accounts: asset units, EXTERNAL accounts, referenced transactions

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-05

Phase 4 posts what happens at an exchange (Binance) into the same books:

* units: ``currency`` also holds exchange assets (BTC, USDT, 1000SATS...),
  so it widens from 3 letters to 2-16 letters or digits;
* ``EXTERNAL`` accounts mirror a balance held outside (an exchange wallet);
  ``label`` names accounts that have no account-service record;
* an exchange leg has no payment: it is identified by a UNIQUE ``reference``
  instead, so each leg is posted at most once. Exactly one of ``payment_id``
  and ``reference`` is set;
* ``description`` and ``occurred_at`` (when it happened at the exchange);
* a new database invariant: a posting's account holds the transaction's unit.
  With "debits equal credits" from 0001, every unit now balances on its own.

Widening a VARCHAR and adding nullable columns rewrites no rows, so the
append-only triggers are not involved.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "ledger"
UNIT_CODE_CHECK = "currency ~ '^[A-Z0-9]{2,16}$'"
KINDS = (
    "'TRANSFER', 'DEPOSIT', 'EXCHANGE_OPENING', 'EXCHANGE_DEPOSIT', "
    "'EXCHANGE_WITHDRAWAL', 'EXCHANGE_TRADE', 'EXCHANGE_FEE'"
)


def upgrade() -> None:
    # -- ledger_accounts -------------------------------------------------------------
    op.drop_constraint("ck_ledger_accounts_currency_iso4217", "ledger_accounts", schema=SCHEMA)
    op.drop_constraint("ck_ledger_accounts_kind_valid", "ledger_accounts", schema=SCHEMA)
    op.alter_column(
        "ledger_accounts", "currency", type_=sa.String(16), existing_nullable=False, schema=SCHEMA
    )
    op.add_column("ledger_accounts", sa.Column("label", sa.String(120)), schema=SCHEMA)
    op.create_check_constraint(
        "ck_ledger_accounts_currency_unit_code", "ledger_accounts", UNIT_CODE_CHECK, schema=SCHEMA
    )
    op.create_check_constraint(
        "ck_ledger_accounts_kind_valid",
        "ledger_accounts",
        "kind IN ('CUSTOMER', 'SYSTEM', 'EXTERNAL')",
        schema=SCHEMA,
    )

    # -- transactions ----------------------------------------------------------------
    op.drop_constraint("ck_transactions_currency_iso4217", "transactions", schema=SCHEMA)
    op.drop_constraint("ck_transactions_kind_valid", "transactions", schema=SCHEMA)
    op.alter_column(
        "transactions", "currency", type_=sa.String(16), existing_nullable=False, schema=SCHEMA
    )
    op.alter_column(
        "transactions", "kind", type_=sa.String(24), existing_nullable=False, schema=SCHEMA
    )
    op.alter_column("transactions", "payment_id", nullable=True, schema=SCHEMA)
    op.add_column("transactions", sa.Column("reference", sa.String(200)), schema=SCHEMA)
    op.add_column("transactions", sa.Column("description", sa.String(300)), schema=SCHEMA)
    op.add_column(
        "transactions", sa.Column("occurred_at", sa.DateTime(timezone=True)), schema=SCHEMA
    )
    op.create_unique_constraint(
        "uq_transactions_reference", "transactions", ["reference"], schema=SCHEMA
    )
    op.create_check_constraint(
        "ck_transactions_currency_unit_code", "transactions", UNIT_CODE_CHECK, schema=SCHEMA
    )
    op.create_check_constraint(
        "ck_transactions_kind_valid", "transactions", f"kind IN ({KINDS})", schema=SCHEMA
    )
    op.create_check_constraint(
        "ck_transactions_payment_id_xor_reference",
        "transactions",
        "(payment_id IS NULL) <> (reference IS NULL)",
        schema=SCHEMA,
    )

    # -- every posting is in its transaction's unit -------------------------------------
    op.execute(
        f"""
        CREATE FUNCTION {SCHEMA}.assert_posting_unit() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE
            account_unit     varchar;
            transaction_unit varchar;
        BEGIN
            SELECT currency INTO account_unit
              FROM {SCHEMA}.ledger_accounts WHERE id = NEW.account_id;
            SELECT currency INTO transaction_unit
              FROM {SCHEMA}.transactions WHERE id = NEW.transaction_id;
            IF account_unit IS DISTINCT FROM transaction_unit THEN
                RAISE EXCEPTION 'posting to account % (%) in a % transaction %',
                    NEW.account_id, account_unit, transaction_unit, NEW.transaction_id
                    USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        f"""
        CREATE TRIGGER postings_unit_matches
            BEFORE INSERT ON {SCHEMA}.postings
            FOR EACH ROW EXECUTE FUNCTION {SCHEMA}.assert_posting_unit()
        """
    )


def downgrade() -> None:
    # Only possible while no exchange activity has been posted (it would not fit 0001).
    op.execute(f"DROP TRIGGER postings_unit_matches ON {SCHEMA}.postings")
    op.execute(f"DROP FUNCTION {SCHEMA}.assert_posting_unit()")
    op.drop_constraint("ck_transactions_payment_id_xor_reference", "transactions", schema=SCHEMA)
    op.drop_constraint("ck_transactions_kind_valid", "transactions", schema=SCHEMA)
    op.drop_constraint("ck_transactions_currency_unit_code", "transactions", schema=SCHEMA)
    op.drop_constraint("uq_transactions_reference", "transactions", schema=SCHEMA)
    op.drop_column("transactions", "occurred_at", schema=SCHEMA)
    op.drop_column("transactions", "description", schema=SCHEMA)
    op.drop_column("transactions", "reference", schema=SCHEMA)
    op.alter_column("transactions", "payment_id", nullable=False, schema=SCHEMA)
    op.alter_column("transactions", "kind", type_=sa.String(16), schema=SCHEMA)
    op.alter_column("transactions", "currency", type_=sa.String(3), schema=SCHEMA)
    op.create_check_constraint(
        "ck_transactions_kind_valid",
        "transactions",
        "kind IN ('TRANSFER', 'DEPOSIT')",
        schema=SCHEMA,
    )
    op.create_check_constraint(
        "ck_transactions_currency_iso4217",
        "transactions",
        "currency ~ '^[A-Z]{3}$'",
        schema=SCHEMA,
    )
    op.drop_constraint("ck_ledger_accounts_kind_valid", "ledger_accounts", schema=SCHEMA)
    op.drop_constraint("ck_ledger_accounts_currency_unit_code", "ledger_accounts", schema=SCHEMA)
    op.drop_column("ledger_accounts", "label", schema=SCHEMA)
    op.alter_column("ledger_accounts", "currency", type_=sa.String(3), schema=SCHEMA)
    op.create_check_constraint(
        "ck_ledger_accounts_kind_valid",
        "ledger_accounts",
        "kind IN ('CUSTOMER', 'SYSTEM')",
        schema=SCHEMA,
    )
    op.create_check_constraint(
        "ck_ledger_accounts_currency_iso4217",
        "ledger_accounts",
        "currency ~ '^[A-Z]{3}$'",
        schema=SCHEMA,
    )
