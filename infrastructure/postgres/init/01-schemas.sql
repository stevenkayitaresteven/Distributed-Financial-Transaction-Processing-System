-- Runs once, when the Postgres data volume is first initialised
-- (docker-entrypoint-initdb.d). Later schema changes go through each
-- service's Alembic migrations, never through this file.
--
-- Database-per-service, implemented as schema-per-service inside one cluster:
-- each service owns exactly one schema, and its connections set search_path to it.
-- A service must never read another service's schema directly: it calls that
-- service's API, or consumes its events.

CREATE SCHEMA IF NOT EXISTS accounts;       -- account-service
CREATE SCHEMA IF NOT EXISTS payments;       -- payment-service
CREATE SCHEMA IF NOT EXISTS ledger;         -- ledger-service
CREATE SCHEMA IF NOT EXISTS risk;           -- risk-service
CREATE SCHEMA IF NOT EXISTS settlement;     -- settlement-service
CREATE SCHEMA IF NOT EXISTS notifications;  -- notification-service
CREATE SCHEMA IF NOT EXISTS exchange;       -- exchange-service

-- Money columns are compared and summed exactly: use BIGINT minor units
-- (see shared/schemas/money.py). Timestamps are always stored with time zone,
-- and the database's default time zone is UTC.
DO $$
BEGIN
    EXECUTE format('ALTER DATABASE %I SET timezone TO %L', current_database(), 'UTC');
END
$$;
