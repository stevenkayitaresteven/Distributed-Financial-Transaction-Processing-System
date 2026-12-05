"""The envelope every event on the bus is wrapped in.

``event_id`` is globally unique and stays the same when an event is delivered
more than once. Redis Streams consumer groups deliver *at least once*, so
consumers use ``event_id`` to deduplicate.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field


class EventEnvelope(BaseModel):
    model_config = ConfigDict(frozen=True)

    event_id: UUID = Field(default_factory=uuid4)
    event_type: str = Field(min_length=1, examples=["payment.created"])
    event_version: int = Field(default=1, ge=1)
    source: str = Field(min_length=1, description="Service that produced the event")
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    correlation_id: str | None = Field(default=None, description="Request ID that caused it")
    payload: dict[str, Any] = Field(default_factory=dict)

    def to_stream_fields(self) -> dict[str, str]:
        # event_id and event_type are duplicated as top-level stream fields so
        # `redis-cli XRANGE` stays readable while debugging.
        return {
            "event_id": str(self.event_id),
            "event_type": self.event_type,
            "event": self.model_dump_json(),
        }

    @classmethod
    def from_stream_fields(cls, fields: dict[str, str]) -> EventEnvelope:
        return cls.model_validate_json(fields["event"])
