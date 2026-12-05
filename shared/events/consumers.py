"""Consumer specs reused by several services."""

from __future__ import annotations

import logging

from shared.events import streams
from shared.events.diagnostics import record_receipt
from shared.events.envelope import EventEnvelope
from shared.utilities.app_factory import ConsumerSpec, ServiceRuntime
from shared.utilities.config import ServiceSettings

logger = logging.getLogger(__name__)


async def _handle_diagnostic_ping(event: EventEnvelope, runtime: ServiceRuntime) -> None:
    first_delivery = await record_receipt(
        runtime.require_redis(), service=runtime.settings.service_name, event=event
    )
    logger.info(
        "diagnostics ping consumed",
        extra={"event_id": str(event.event_id), "duplicate": not first_delivery},
    )


def diagnostics_consumers(settings: ServiceSettings) -> list[ConsumerSpec]:
    """Subscribe this service to the diagnostics stream when diagnostics are enabled."""
    if not settings.diagnostics_enabled:
        return []
    return [ConsumerSpec(stream=streams.DIAGNOSTICS, handler=_handle_diagnostic_ping)]
