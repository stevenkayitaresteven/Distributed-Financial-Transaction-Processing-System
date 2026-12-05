"""Development-only endpoints that prove the event bus works end to end.

POST /v1/diagnostics/events        publish a diagnostics.ping to Redis Streams
GET  /v1/diagnostics/events/{id}   which consumer groups have processed it

Mounted only when DIAGNOSTICS_ENABLED=true.
"""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel

from shared.events import streams
from shared.events.diagnostics import EXPECTED_CONSUMERS, PING_EVENT_TYPE, receipt_key
from shared.events.envelope import EventEnvelope
from shared.utilities.app_factory import ServiceRuntime, get_runtime
from shared.utilities.logging_config import request_id_ctx

router = APIRouter(prefix="/v1/diagnostics", tags=["diagnostics"])


class PublishedPing(BaseModel):
    event_id: UUID
    stream: str
    message_id: str
    expected_consumers: list[str]


class PingReceipts(BaseModel):
    event_id: UUID
    complete: bool
    received_by: dict[str, dict[str, Any]]
    missing: list[str]


@router.post("/events", response_model=PublishedPing, status_code=status.HTTP_202_ACCEPTED)
async def publish_ping(runtime: ServiceRuntime = Depends(get_runtime)) -> PublishedPing:
    event = EventEnvelope(
        event_type=PING_EVENT_TYPE,
        source=runtime.settings.service_name,
        correlation_id=request_id_ctx.get(),
        payload={"purpose": "infrastructure verification"},
    )
    message_id = await runtime.require_publisher().publish(streams.DIAGNOSTICS, event)
    return PublishedPing(
        event_id=event.event_id,
        stream=streams.DIAGNOSTICS,
        message_id=message_id,
        expected_consumers=list(EXPECTED_CONSUMERS),
    )


@router.get("/events/{event_id}", response_model=PingReceipts)
async def ping_receipts(
    event_id: UUID, runtime: ServiceRuntime = Depends(get_runtime)
) -> PingReceipts:
    raw = await runtime.require_redis().hgetall(receipt_key(str(event_id)))
    received = {service: json.loads(value) for service, value in raw.items()}
    missing = [service for service in EXPECTED_CONSUMERS if service not in received]
    return PingReceipts(
        event_id=event_id, complete=not missing, received_by=received, missing=missing
    )
