"""Integration tests run against the live Docker Compose stack (``make up``).

They are skipped, not failed, when the stack is not reachable, so ``pytest``
stays green on a machine that only runs unit tests.
"""

from __future__ import annotations

import os

import httpx
import pytest
from redis.asyncio import Redis
from sqlalchemy.exc import SQLAlchemyError

from scripts.owner_token import MISSING, auth_headers
from shared.utilities.database import Database

GATEWAY_URL = os.environ.get(
    "GATEWAY_URL", f"http://localhost:{os.environ.get('GATEWAY_PORT', '8000')}"
)
REDIS_URL = os.environ.get(
    "INTEGRATION_REDIS_URL", f"redis://localhost:{os.environ.get('REDIS_PORT', '16379')}/0"
)
# Same defaults as docker-compose.yml; `make test-integration` exports your .env values.
DATABASE_URL = os.environ.get(
    "INTEGRATION_DATABASE_URL",
    "postgresql+asyncpg://{user}:{password}@localhost:{port}/{db}".format(
        user=os.environ.get("POSTGRES_USER", "fintech"),
        password=os.environ.get("POSTGRES_PASSWORD", "fintech_dev_password"),
        port=os.environ.get("POSTGRES_PORT", "15432"),
        db=os.environ.get("POSTGRES_DB", "fintech"),
    ),
)


def pytest_collection_modifyitems(items):
    for item in items:
        if "tests/integration" in str(item.fspath):
            item.add_marker(pytest.mark.integration)


@pytest.fixture(scope="session")
def gateway() -> httpx.Client:
    """The gateway, called as its owner (the API token from ``make owner``)."""
    client = httpx.Client(
        base_url=GATEWAY_URL, headers=auth_headers(), timeout=10.0, trust_env=False
    )
    try:
        client.get("/health/live").raise_for_status()
    except httpx.HTTPError:
        pytest.skip(f"stack not reachable at {GATEWAY_URL}; run `make up` first")
    if not auth_headers():
        pytest.fail(MISSING)
    yield client
    client.close()


@pytest.fixture
async def redis() -> Redis:
    client = Redis.from_url(REDIS_URL, decode_responses=True, protocol=2)
    try:
        await client.ping()
    except Exception:
        pytest.skip(f"Redis not reachable at {REDIS_URL}; run `make up` first")
    yield client
    await client.aclose()


@pytest.fixture
async def ledger_db() -> Database:
    """Direct access to the ledger schema, for tests of the database's own guarantees."""
    database = Database(
        DATABASE_URL, schema="ledger", application_name="integration-tests", pool_size=25
    )
    try:
        await database.ping()
    except (OSError, SQLAlchemyError) as exc:
        await database.dispose()
        pytest.skip(
            f"PostgreSQL not reachable ({type(exc).__name__}); run `make up`, and run the "
            "tests through `make test-integration` so your .env credentials are used"
        )
    yield database
    await database.dispose()
