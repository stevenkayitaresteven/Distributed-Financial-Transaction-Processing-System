"""The body of every service's Alembic ``migrations/env.py``.

Each service owns one schema and migrates it independently:

* the database URL comes from ``DATABASE_URL`` (never from alembic.ini);
* the version table lives inside the service's schema, so services never
  share migration history;
* a transaction-scoped advisory lock, keyed by the schema, serialises two
  deploys that migrate the same service at the same moment.

A service's env.py is then two lines::

    from services.ledger_service.app.models import SCHEMA, Base
    run_migrations(target_metadata=Base.metadata, schema=SCHEMA)
"""

from __future__ import annotations

import asyncio
import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import MetaData, pool, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine


def database_url() -> str:
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL must be set to run migrations")
    return url


def run_migrations(*, target_metadata: MetaData, schema: str) -> None:
    config = context.config
    if config.config_file_name is not None:
        fileConfig(config.config_file_name, disable_existing_loggers=False)

    def configure(**kwargs: object) -> None:
        context.configure(
            target_metadata=target_metadata,
            version_table_schema=schema,
            include_schemas=True,
            include_name=lambda name, type_, _parent: type_ != "schema" or name == schema,
            compare_type=True,
            **kwargs,
        )

    def run_offline() -> None:
        """Emit SQL to stdout (``alembic upgrade head --sql``) for DBA review."""
        configure(url=database_url(), literal_binds=True, dialect_opts={"paramstyle": "named"})
        with context.begin_transaction():
            context.run_migrations()

    def run_sync(connection: Connection) -> None:
        configure(connection=connection)
        with context.begin_transaction():
            connection.execute(
                text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": schema}
            )
            connection.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{schema}"'))
            context.run_migrations()

    async def run_online() -> None:
        engine = create_async_engine(database_url(), poolclass=pool.NullPool)
        async with engine.connect() as connection:
            await connection.run_sync(run_sync)
        await engine.dispose()

    if context.is_offline_mode():
        run_offline()
    else:
        asyncio.run(run_online())
