"""The event log: every business event on the bus, newest first, and live.

``GET /v1/events``      reads the Redis Streams directly (XREVRANGE), merged across
                        streams by entry ID, which is time-ordered. Filters let an
                        operator follow one payment or one request
                        (``correlation_id``) through every service it touched.
``WS  /v1/events/live`` pushes each new event to connected dashboards as it is
                        published, so pages update without polling.

Read-only: the gateway never acknowledges or consumes anything. It reads the
streams as an observer, outside every consumer group, so it cannot disturb
delivery to the services.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field
from redis.asyncio import Redis
from redis.exceptions import RedisError
from starlette.websockets import WebSocketState

from shared.events import streams
from shared.utilities.app_factory import ServiceRuntime, get_runtime

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1/events", tags=["events"])


# Short names accepted by ?stream= ("payments" -> "dfps.payments").
def short_name(stream: str) -> str:
    return stream.removeprefix(f"{streams.PREFIX}.")


STREAMS: dict[str, str] = {
    short_name(name): name for name in (*streams.BUSINESS, streams.DIAGNOSTICS)
}
BUSINESS_NAMES = [short_name(name) for name in streams.BUSINESS]
StreamName = Literal["accounts", "payments", "risk", "ledger", "notifications", "diagnostics"]

PAGE_SIZE = 200  # entries per XREVRANGE round trip
SCAN_BUDGET = 5_000  # entries examined per stream per request when filtering
HEARTBEAT_SECONDS = 20.0
SUBSCRIBER_QUEUE = 512  # events buffered per dashboard before it is considered too slow


class StreamEvent(BaseModel):
    id: str = Field(description="Redis stream entry ID (milliseconds-sequence)")
    stream: str
    event_id: UUID
    event_type: str
    source: str
    occurred_at: datetime
    correlation_id: str | None = None
    payload: dict[str, Any]


class EventPage(BaseModel):
    items: list[StreamEvent]
    next_before: str | None = Field(
        default=None, description="Pass as ?before= for the next (older) page"
    )


def entry_key(entry_id: str) -> tuple[int, int]:
    ms, _, seq = entry_id.partition("-")
    return int(ms), int(seq or 0)


def parse_entry(stream: str, entry_id: str, fields: dict[str, str] | None) -> StreamEvent | None:
    """An entry as the dashboard sees it, or ``None`` if it is not a valid event."""
    if not fields or "event" not in fields:
        return None
    try:
        data = json.loads(fields["event"])
        return StreamEvent(
            id=entry_id,
            stream=stream,
            event_id=data["event_id"],
            event_type=data["event_type"],
            source=data["source"],
            occurred_at=data["occurred_at"],
            correlation_id=data.get("correlation_id"),
            payload=data.get("payload") or {},
        )
    except (ValueError, KeyError, TypeError):
        return None


_ACCOUNT_KEYS = ("account_id", "source_account_id", "destination_account_id")


def build_filter(
    event_types: Iterable[str] | None,
    correlation_id: str | None,
    payment_id: UUID | None,
    account_id: UUID | None,
) -> Callable[[StreamEvent], bool] | None:
    types = set(event_types or ())
    payment = str(payment_id) if payment_id else None
    account = str(account_id) if account_id else None
    if not (types or correlation_id or payment or account):
        return None

    def matches(event: StreamEvent) -> bool:
        if types and event.event_type not in types:
            return False
        if correlation_id and event.correlation_id != correlation_id:
            return False
        if payment and event.payload.get("payment_id") != payment:
            return False
        return not account or any(event.payload.get(key) == account for key in _ACCOUNT_KEYS)

    return matches


async def scan_stream(
    redis: Redis,
    stream: str,
    *,
    before: str | None,
    wanted: int,
    matches: Callable[[StreamEvent], bool] | None,
) -> tuple[list[StreamEvent], str | None]:
    """Newest-first events older than ``before``.

    Returns ``(events, floor)``. ``floor`` is the oldest entry examined when the
    scan stopped before the start of the stream, else ``None``: below it, this
    stream has not been read.
    """
    found: list[StreamEvent] = []
    upper = f"({before}" if before else "+"
    examined = 0
    while True:
        batch = await redis.xrevrange(stream, max=upper, min="-", count=PAGE_SIZE)
        for entry_id, fields in batch:
            examined += 1
            event = parse_entry(stream, entry_id, fields)
            if event is not None and (matches is None or matches(event)):
                found.append(event)
        if len(batch) < PAGE_SIZE:
            return found, None
        last_id = batch[-1][0]
        if len(found) >= wanted or examined >= SCAN_BUDGET:
            return found, last_id
        upper = f"({last_id}"


async def read_events(
    redis: Redis,
    stream_keys: list[str],
    *,
    before: str | None,
    limit: int,
    matches: Callable[[StreamEvent], bool] | None,
) -> EventPage:
    scans = await asyncio.gather(
        *(
            scan_stream(redis, key, before=before, wanted=limit, matches=matches)
            for key in stream_keys
        )
    )
    # Below the highest floor, some stream was not read: stop there so the merged
    # order stays exact, and let the next page continue from it.
    floors = [floor for _, floor in scans if floor is not None]
    cutoff = max(floors, key=entry_key) if floors else None
    merged = [
        event
        for events, _ in scans
        for event in events
        if cutoff is None or entry_key(event.id) >= entry_key(cutoff)
    ]
    merged.sort(key=lambda event: (entry_key(event.id), event.stream), reverse=True)
    if len(merged) > limit:
        return EventPage(items=merged[:limit], next_before=merged[limit - 1].id)
    return EventPage(items=merged, next_before=cutoff)


@router.get("", response_model=EventPage)
async def list_events(
    runtime: ServiceRuntime = Depends(get_runtime),
    stream: list[StreamName] | None = Query(None, description="Default: every business stream"),
    event_type: list[str] | None = Query(None, examples=["payment.created"]),
    correlation_id: str | None = Query(None, max_length=64),
    payment_id: UUID | None = None,
    account_id: UUID | None = None,
    before: str | None = Query(None, pattern=r"^\d{1,20}-\d{1,20}$"),
    limit: int = Query(100, ge=1, le=500),
) -> EventPage:
    keys = [STREAMS[name] for name in stream] if stream else list(streams.BUSINESS)
    return await read_events(
        runtime.require_redis(),
        keys,
        before=before,
        limit=limit,
        matches=build_filter(event_type, correlation_id, payment_id, account_id),
    )


class Subscriber:
    """One connected dashboard. ``None`` in the queue only wakes the sender."""

    def __init__(self) -> None:
        self.queue: asyncio.Queue[StreamEvent | None] = asyncio.Queue(maxsize=SUBSCRIBER_QUEUE)
        self.overflowed = False
        self.closed = False

    def offer(self, event: StreamEvent) -> None:
        if self.overflowed or self.closed:
            return
        try:
            self.queue.put_nowait(event)
        except asyncio.QueueFull:
            # A client this far behind is better off reconnecting and refetching.
            # (A full queue never blocks the sender, so it sees the flag at once.)
            self.overflowed = True

    def close(self) -> None:
        self.closed = True
        with contextlib.suppress(asyncio.QueueFull):
            self.queue.put_nowait(None)


class EventBroadcaster:
    """One XREAD loop per gateway process, fanned out to every connected dashboard."""

    def __init__(self, redis: Redis, stream_keys: Iterable[str], *, block_ms: int = 5_000) -> None:
        self._redis = redis
        self._stream_keys = tuple(stream_keys)
        self._block_ms = block_ms
        self._subscribers: set[Subscriber] = set()
        self._task: asyncio.Task[None] | None = None
        self.delivered = 0

    @property
    def subscribers(self) -> int:
        return len(self._subscribers)

    def subscribe(self) -> Subscriber:
        subscriber = Subscriber()
        self._subscribers.add(subscriber)
        return subscriber

    def unsubscribe(self, subscriber: Subscriber) -> None:
        self._subscribers.discard(subscriber)

    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name="event-broadcaster")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    async def _positions(self) -> dict[str, str]:
        # Resolve "$" once: re-sending "$" on every XREAD would skip whatever was
        # published between two reads.
        positions: dict[str, str] = {}
        for key in self._stream_keys:
            latest = await self._redis.xrevrange(key, max="+", min="-", count=1)
            positions[key] = latest[0][0] if latest else "0-0"
        return positions

    async def _run(self) -> None:
        positions: dict[str, str] | None = None
        while True:
            try:
                if positions is None:
                    positions = await self._positions()
                response = await self._redis.xread(positions, count=500, block=self._block_ms)
            except asyncio.CancelledError:
                raise
            except (RedisError, OSError) as exc:
                logger.warning("event broadcaster: redis unavailable", extra={"error": str(exc)})
                await asyncio.sleep(1.0)
                continue
            for stream, entries in response or ():
                for entry_id, fields in entries:
                    positions[stream] = entry_id
                    event = parse_entry(stream, entry_id, fields)
                    if event is None:
                        continue
                    self.delivered += 1
                    for subscriber in tuple(self._subscribers):
                        subscriber.offer(event)


def _message(kind: str, **data: Any) -> dict[str, Any]:
    return {"type": kind, "at": datetime.now(UTC).isoformat(), **data}


@router.websocket("/live")
async def live_events(websocket: WebSocket) -> None:
    """Push every business event as it is published.

    Messages: ``hello`` once, then ``event`` (with the same shape as
    ``GET /v1/events`` items) and a ``heartbeat`` every 20 s of silence. A client
    that falls too far behind is closed with code 1013 and should reconnect.
    """
    broadcaster: EventBroadcaster | None = websocket.app.state.runtime.resources.get("broadcaster")
    await websocket.accept()
    if broadcaster is None:  # REDIS_URL not configured
        await websocket.close(code=1011, reason="event feed unavailable")
        return
    subscriber = broadcaster.subscribe()
    receiver = asyncio.create_task(_until_disconnect(websocket, subscriber))
    try:
        await websocket.send_json(_message("hello", streams=BUSINESS_NAMES))
        while not subscriber.closed:
            if subscriber.overflowed:
                await websocket.close(code=1013, reason="client too slow; reconnect")
                return
            try:
                event = await asyncio.wait_for(subscriber.queue.get(), HEARTBEAT_SECONDS)
            except TimeoutError:
                await websocket.send_json(_message("heartbeat"))
                continue
            if event is not None:
                await websocket.send_json(_message("event", event=event.model_dump(mode="json")))
    except (WebSocketDisconnect, RuntimeError):
        pass  # client went away mid-send
    finally:
        broadcaster.unsubscribe(subscriber)
        receiver.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await receiver
        if websocket.application_state is not WebSocketState.DISCONNECTED:
            with contextlib.suppress(RuntimeError):
                await websocket.close()


async def _until_disconnect(websocket: WebSocket, subscriber: Subscriber) -> None:
    """Drain client frames (we expect none) so a close is noticed immediately."""
    with contextlib.suppress(WebSocketDisconnect, RuntimeError):
        while True:
            await websocket.receive_text()
    subscriber.close()
