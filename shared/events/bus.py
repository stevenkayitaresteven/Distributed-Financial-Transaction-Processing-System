"""Redis Streams event bus: a publisher and a consumer-group worker.

Delivery semantics
------------------
* Each *consumer group* (one per service) receives every event on a stream.
  That is the fan-out: payment -> ledger, risk and notification.
* Instances of the same service share their group, so each event is processed
  by exactly one instance of that service.
* A message is acknowledged (XACK) only after its handler succeeds. If a handler
  fails or the process crashes, the message stays in the group's pending list
  and is retried. Delivery is therefore *at least once*, and handlers must be
  idempotent (deduplicate on ``event_id``).
* A message that can never be processed goes to a dead-letter stream, so one bad
  message cannot block the consumer forever: one that cannot be parsed, or one
  whose handler raises ``PermanentEventError``. Any other handler error is
  treated as transient (database restarting...) and the message is retried.
* While a handler runs, the event's ``correlation_id`` is bound as the request
  ID, so log lines, and any events the handler emits, carry the ID of the HTTP
  request that started the chain.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from redis.asyncio import Redis
from redis.exceptions import RedisError, ResponseError

from shared.events.envelope import EventEnvelope
from shared.events.streams import dead_letter
from shared.utilities.logging_config import request_id_ctx

logger = logging.getLogger(__name__)

EventHandler = Callable[[EventEnvelope], Awaitable[None]]


class PermanentEventError(Exception):
    """Raised by a handler when retrying the event can never succeed.

    Examples: a payload that does not match its contract, or an event about a
    payment that does not exist. The consumer moves the message to the
    dead-letter stream for a human to inspect, instead of retrying it forever.
    """


class EventPublisher:
    def __init__(self, redis: Redis, *, maxlen: int = 100_000) -> None:
        self._redis = redis
        self._maxlen = maxlen

    async def publish(self, stream: str, event: EventEnvelope) -> str:
        """Append an event; returns the Redis stream entry ID.

        ``maxlen`` (approximate) caps memory. Streams are a transport, not the
        system of record: from Phase 2, PostgreSQL (transactional outbox +
        ledger) holds the durable history.
        """
        message_id = await self._redis.xadd(
            stream, event.to_stream_fields(), maxlen=self._maxlen, approximate=True
        )
        logger.debug(
            "event published",
            extra={
                "stream": stream,
                "event_type": event.event_type,
                "event_id": str(event.event_id),
            },
        )
        return message_id


class StreamConsumer:
    def __init__(
        self,
        redis: Redis,
        *,
        stream: str,
        group: str,
        consumer: str,
        handler: EventHandler,
        batch_size: int = 10,
        block_ms: int = 2000,
        pending_retry_interval_s: float = 30.0,
    ) -> None:
        self._redis = redis
        self.stream = stream
        self.group = group
        self.consumer = consumer
        self._handler = handler
        self._batch_size = batch_size
        self._block_ms = block_ms
        self._pending_retry_interval_s = pending_retry_interval_s

        self.processed = 0
        self.failed = 0
        self.dead_lettered = 0
        self.last_poll_monotonic: float | None = None
        self._task: asyncio.Task[None] | None = None

    # -- lifecycle -------------------------------------------------------------

    def start(self) -> asyncio.Task[None]:
        self._task = asyncio.create_task(self.run(), name=f"consumer:{self.stream}:{self.group}")
        return self._task

    async def stop(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._task

    async def ensure_group(self) -> None:
        try:
            # id="0": a group created after events were published still sees them.
            await self._redis.xgroup_create(self.stream, self.group, id="0", mkstream=True)
            logger.info(
                "consumer group created", extra={"stream": self.stream, "group": self.group}
            )
        except ResponseError as exc:
            if "BUSYGROUP" not in str(exc):  # group already exists: fine
                raise

    async def run(self) -> None:
        backoff = 0.5
        group_ready = False
        last_pending_sweep = 0.0
        while True:
            try:
                if not group_ready:
                    await self.ensure_group()
                    group_ready = True
                # Retry messages delivered earlier but never acked: by a handler
                # failure here, or by an instance of this service that crashed.
                if time.monotonic() - last_pending_sweep >= self._pending_retry_interval_s:
                    await self._reclaim_stale()
                    last_pending_sweep = time.monotonic()
                await self._read_batch(">")
                backoff = 0.5
            except asyncio.CancelledError:
                raise
            except RedisError as exc:
                if "NOGROUP" in str(exc):  # stream/group deleted under us: recreate
                    group_ready = False
                logger.warning(
                    "event consumer cannot reach Redis; retrying",
                    extra={"stream": self.stream, "error": str(exc), "retry_in_s": backoff},
                )
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 5.0)
            except Exception:
                # Never let one unexpected error silently kill the consumer.
                logger.exception("event consumer loop error", extra={"stream": self.stream})
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 5.0)

    # -- processing ------------------------------------------------------------

    async def _reclaim_stale(self) -> int:
        """XAUTOCLAIM entries idle longer than the retry interval in *any* group member."""
        _next_id, messages, *_deleted = await self._redis.xautoclaim(
            self.stream,
            self.group,
            self.consumer,
            min_idle_time=int(self._pending_retry_interval_s * 1000),
            start_id="0-0",
            count=self._batch_size,
        )
        for message_id, fields in messages:
            await self._process(message_id, fields)
        return len(messages)

    async def _read_batch(self, start_id: str) -> int:
        response = await self._redis.xreadgroup(
            self.group,
            self.consumer,
            {self.stream: start_id},
            count=self._batch_size,
            block=self._block_ms,
        )
        self.last_poll_monotonic = time.monotonic()
        handled = 0
        for _stream, messages in _iter_streams(response):
            for message_id, fields in messages:
                await self._process(message_id, fields)
                handled += 1
        return handled

    async def _process(self, message_id: str, fields: dict[str, str] | None) -> None:
        if not fields:  # entry was trimmed from the stream while pending
            await self._redis.xack(self.stream, self.group, message_id)
            return
        try:
            event = EventEnvelope.from_stream_fields(fields)
        except Exception as exc:
            await self._dead_letter(message_id, fields, f"unparseable event: {exc}")
            return
        token = request_id_ctx.set(event.correlation_id)
        try:
            await self._handler(event)
        except PermanentEventError as exc:
            await self._dead_letter(message_id, fields, f"permanent failure: {exc}")
            return
        except Exception:
            self.failed += 1
            logger.exception(
                "event handler failed; message stays pending for retry",
                extra={
                    "stream": self.stream,
                    "message_id": message_id,
                    "event_id": str(event.event_id),
                    "event_type": event.event_type,
                },
            )
            return
        finally:
            request_id_ctx.reset(token)
        await self._redis.xack(self.stream, self.group, message_id)
        self.processed += 1

    async def _dead_letter(self, message_id: str, fields: dict[str, str], reason: str) -> None:
        target = dead_letter(self.stream)
        await self._redis.xadd(
            target,
            {**fields, "dlq_reason": reason, "dlq_source_id": message_id, "dlq_group": self.group},
        )
        await self._redis.xack(self.stream, self.group, message_id)
        self.dead_lettered += 1
        logger.error(
            "event moved to dead-letter stream",
            extra={"stream": self.stream, "dead_letter_stream": target, "reason": reason},
        )

    # -- health ------------------------------------------------------------------

    async def health(self) -> dict[str, Any]:
        if self._task is not None and self._task.done():
            raise RuntimeError("consumer task has stopped")
        if self.last_poll_monotonic is None:
            raise RuntimeError("consumer has not polled Redis yet")
        since_poll = time.monotonic() - self.last_poll_monotonic
        # A healthy consumer polls at least once per block interval.
        if since_poll > (self._block_ms / 1000) * 3 + 5:
            raise RuntimeError(f"consumer has not polled Redis for {since_poll:.1f}s")
        return {
            "stream": self.stream,
            "group": self.group,
            "processed": self.processed,
            "failed": self.failed,
            "dead_lettered": self.dead_lettered,
            "seconds_since_poll": round(since_poll, 2),
        }


def _iter_streams(response: Any) -> list[tuple[str, list[tuple[str, dict[str, str] | None]]]]:
    """XREADGROUP reply as [(stream, [(message_id, fields), ...])].

    Assumes a RESP2 client, as built by ``shared.utilities.redis_client.create_redis``.
    """
    return list(response) if response else []
