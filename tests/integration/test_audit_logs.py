"""The audit logs on the running stack: owner-only, intact, and append-only in PostgreSQL."""

from __future__ import annotations

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from tests.integration.conftest import DATABASE_URL, GATEWAY_URL


def test_the_owner_log_is_intact_and_only_the_owner_reads_it(gateway: httpx.Client):
    response = gateway.get("/v1/audit", params={"limit": 5})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["chain"]["intact"], body["chain"]
    assert len(body["entries"]) <= 5
    anonymous = httpx.get(f"{GATEWAY_URL}/v1/audit", timeout=10.0, trust_env=False)
    assert anonymous.status_code == 401


def test_the_exchange_and_signer_logs_are_intact(gateway: httpx.Client):
    response = gateway.get("/v1/exchange/audit", params={"limit": 20})
    if response.status_code == 503:
        pytest.skip("the exchange-service has no database here")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["exchange"]["chain"]["intact"], body["exchange"]["chain"]
    events = {entry["event"] for entry in body["exchange"]["entries"]}
    assert "configured" in events or body["exchange"]["chain"]["entries"] > 20
    signer = body["signer"]
    if signer["available"]:
        assert signer["chain"]["intact"] and signer["entries_check"]["intact"], signer


@pytest.mark.parametrize("table", ["auth.audit_log", "exchange.audit_log"])
async def test_no_entry_can_be_changed_or_removed(table: str):
    engine = create_async_engine(DATABASE_URL, poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except (OSError, SQLAlchemyError) as exc:
        await engine.dispose()
        pytest.skip(f"PostgreSQL not reachable: {exc}")
    try:
        statements = [f"TRUNCATE {table}"]  # refused even when the table is empty
        async with engine.connect() as conn:
            if (await conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one():
                statements += [f"UPDATE {table} SET event = event", f"DELETE FROM {table}"]
        for statement in statements:
            async with engine.connect() as conn:
                transaction = await conn.begin()
                try:  # rolled back whatever happens: this must never erase a real log
                    with pytest.raises(DBAPIError, match="append-only"):
                        await conn.execute(text(statement))
                finally:
                    await transaction.rollback()
    finally:
        await engine.dispose()
