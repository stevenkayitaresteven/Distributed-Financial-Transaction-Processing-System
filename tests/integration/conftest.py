"""Integration tests run against the live Docker Compose stack (``make up``).

They are skipped, not failed, when the stack is not reachable, so ``pytest``
stays green on a machine that only runs unit tests.
"""

from __future__ import annotations

import os

import httpx
import pytest
from redis.asyncio import Redis

GATEWAY_URL = os.environ.get(
    "GATEWAY_URL", f"http://localhost:{os.environ.get('GATEWAY_PORT', '8000')}"
)
REDIS_URL = os.environ.get(
    "INTEGRATION_REDIS_URL", f"redis://localhost:{os.environ.get('REDIS_PORT', '16379')}/0"
)


def pytest_collection_modifyitems(items):
    for item in items:
        if "tests/integration" in str(item.fspath):
            item.add_marker(pytest.mark.integration)


@pytest.fixture(scope="session")
def gateway() -> httpx.Client:
    client = httpx.Client(base_url=GATEWAY_URL, timeout=10.0, trust_env=False)
    try:
        client.get("/health/live").raise_for_status()
    except httpx.HTTPError:
        pytest.skip(f"stack not reachable at {GATEWAY_URL}; run `make up` first")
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
