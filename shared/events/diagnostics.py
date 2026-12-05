"""Event-bus round-trip diagnostics.

The payment service publishes a ``diagnostics.ping`` event. Ledger, risk and
notification each consume it through their own consumer group, following the
architecture's fan-out, and record a receipt in Redis. One check then proves:

    HTTP -> gateway -> payment-service -> Redis Stream -> 3 consumer groups -> Redis

Receipts are written with HSETNX: a redelivered ping does not overwrite the
first receipt. That is the same idempotent-consumer rule that business events
will follow.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Final

from redis.asyncio import Redis

from shared.events.envelope import EventEnvelope

PING_EVENT_TYPE: Final = "diagnostics.ping"
EXPECTED_CONSUMERS: Final = ("ledger-service", "risk-service", "notification-service")
RECEIPT_TTL_SECONDS: Final = 3600


def receipt_key(event_id: str) -> str:
    return f"dfps:diagnostics:receipts:{event_id}"


async def record_receipt(redis: Redis, *, service: str, event: EventEnvelope) -> bool:
    """Record that ``service`` consumed ``event``. Returns False for a duplicate delivery."""
    if event.event_type != PING_EVENT_TYPE:
        return False
    now = datetime.now(UTC)
    receipt = json.dumps(
        {
            "received_at": now.isoformat(),
            "lag_ms": round((now - event.occurred_at).total_seconds() * 1000, 2),
        }
    )
    key = receipt_key(str(event.event_id))
    created = bool(await redis.hsetnx(key, service, receipt))
    await redis.expire(key, RECEIPT_TTL_SECONDS)
    return created
