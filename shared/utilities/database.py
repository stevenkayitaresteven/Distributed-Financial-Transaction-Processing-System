"""Async PostgreSQL access with SQLAlchemy 2 + asyncpg.

One ``Database`` per service process owns a connection pool. Every connection is
pinned to the service's own schema through ``search_path``, and gets a
``statement_timeout`` and an ``application_name``. In ``pg_stat_activity``
you can then see which service holds which connection.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from fastapi import Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from shared.utilities.config import ServiceSettings


class SchemaNotAvailableError(RuntimeError):
    """The service's schema does not exist, so its tables are unreachable."""


class Database:
    def __init__(
        self,
        url: str,
        *,
        schema: str | None,
        application_name: str,
        pool_size: int = 5,
        max_overflow: int = 5,
        pool_timeout: float = 5.0,
        statement_timeout_ms: int = 5000,
    ) -> None:
        server_settings = {
            "application_name": application_name,
            "statement_timeout": str(statement_timeout_ms),
            "timezone": "UTC",
        }
        if schema:
            server_settings["search_path"] = schema

        self.schema = schema
        self.engine: AsyncEngine = create_async_engine(
            url,
            pool_size=pool_size,
            max_overflow=max_overflow,
            pool_timeout=pool_timeout,
            pool_pre_ping=True,  # transparently replace connections Postgres has closed
            connect_args={"server_settings": server_settings},
        )
        self.session_factory = async_sessionmaker(self.engine, expire_on_commit=False)

    @classmethod
    def from_settings(cls, settings: ServiceSettings) -> Database:
        if not settings.database_url:
            raise ValueError("DATABASE_URL is not configured")
        return cls(
            settings.database_url,
            schema=settings.db_schema,
            application_name=settings.service_name,
            pool_size=settings.db_pool_size,
            max_overflow=settings.db_max_overflow,
            pool_timeout=settings.db_pool_timeout_seconds,
            statement_timeout_ms=settings.db_statement_timeout_ms,
        )

    async def ping(self) -> dict[str, Any]:
        """Readiness probe: one round trip that also confirms the schema is reachable."""
        async with self.engine.connect() as conn:
            row = (
                await conn.execute(
                    text(
                        "SELECT current_database() AS database, current_schema() AS schema, "
                        "current_setting('server_version') AS server_version"
                    )
                )
            ).one()
        if self.schema and row.schema != self.schema:
            # current_schema() is NULL when no schema on the search_path exists.
            raise SchemaNotAvailableError(f"schema '{self.schema}' does not exist")
        return {
            "database": row.database,
            "schema": row.schema,
            "server_version": row.server_version,
        }

    async def dispose(self) -> None:
        await self.engine.dispose()


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """FastAPI dependency yielding a session bound to this service's pool.

    The session does not open a transaction. Routes open one explicitly with
    ``async with session.begin():``, so every unit of work commits atomically or
    rolls back as a whole.
    """
    database: Database | None = request.app.state.runtime.db
    if database is None:
        raise RuntimeError("this service has no database configured")
    async with database.session_factory() as session:
        yield session
