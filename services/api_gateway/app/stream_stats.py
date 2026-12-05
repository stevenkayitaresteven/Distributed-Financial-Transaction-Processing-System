"""``GET /v1/system/streams``: the event bus as an operator sees it.

For every stream: how many events it holds, which consumer groups read it, how
far behind each group is (``lag``: published but not yet delivered to the
group; ``pending``: delivered but not yet acknowledged, i.e. in flight or
failing), and how many events were dead-lettered.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from redis.asyncio import Redis
from redis.exceptions import ResponseError

from shared.events import streams
from shared.utilities.app_factory import ServiceRuntime, get_runtime

router = APIRouter(prefix="/v1/system", tags=["system"])


class ConsumerGroupInfo(BaseModel):
    name: str = Field(description="One group per consuming service")
    consumers: int
    pending: int = Field(description="Delivered, not yet acknowledged")
    lag: int | None = Field(description="Published, not yet delivered to this group")
    last_delivered_id: str


class StreamInfo(BaseModel):
    stream: str
    name: str
    producer: str
    exists: bool
    length: int = 0
    last_entry_id: str | None = None
    last_event_at: datetime | None = None
    groups: list[ConsumerGroupInfo] = []
    dead_letter_length: int = 0


class StreamTotals(BaseModel):
    events: int
    pending: int
    lag: int
    dead_letters: int


class StreamsReport(BaseModel):
    checked_at: datetime
    streams: list[StreamInfo]
    totals: StreamTotals


def _entry_time(entry_id: str | None) -> datetime | None:
    if not entry_id or entry_id == "0-0":
        return None
    return datetime.fromtimestamp(int(entry_id.split("-", 1)[0]) / 1000, UTC)


async def describe_stream(redis: Redis, key: str) -> StreamInfo:
    base = {
        "stream": key,
        "name": key.removeprefix(f"{streams.PREFIX}."),
        "producer": streams.PRODUCERS.get(key, "unknown"),
    }
    dead_letters = await redis.xlen(streams.dead_letter(key))
    try:
        info: dict[str, Any] = await redis.xinfo_stream(key)
    except ResponseError:  # the stream does not exist yet: nothing published
        return StreamInfo(**base, exists=False, dead_letter_length=dead_letters)
    groups = await redis.xinfo_groups(key)
    last_id = info.get("last-generated-id")
    return StreamInfo(
        **base,
        exists=True,
        length=int(info.get("length", 0)),
        last_entry_id=last_id,
        last_event_at=_entry_time(last_id),
        groups=[
            ConsumerGroupInfo(
                name=group["name"],
                consumers=int(group["consumers"]),
                pending=int(group["pending"]),
                lag=int(group["lag"]) if group.get("lag") is not None else None,
                last_delivered_id=group["last-delivered-id"],
            )
            for group in groups
        ],
        dead_letter_length=dead_letters,
    )


@router.get("/streams", response_model=StreamsReport)
async def stream_stats(runtime: ServiceRuntime = Depends(get_runtime)) -> StreamsReport:
    redis = runtime.require_redis()
    infos = await asyncio.gather(
        *(describe_stream(redis, key) for key in (*streams.BUSINESS, streams.DIAGNOSTICS))
    )
    groups = [group for info in infos for group in info.groups]
    return StreamsReport(
        checked_at=datetime.now(UTC),
        streams=list(infos),
        totals=StreamTotals(
            events=sum(info.length for info in infos),
            pending=sum(group.pending for group in groups),
            lag=sum(group.lag or 0 for group in groups),
            dead_letters=sum(info.dead_letter_length for info in infos),
        ),
    )
