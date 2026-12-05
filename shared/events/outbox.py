"""Transactional outbox (reliable publishing) and inbox (deduplication).

The problem
-----------
A service must change its database *and* publish an event about the change.
Two separate systems cannot be updated atomically:

* commit, then crash before XADD: the change happened, but nobody hears of it;
* XADD, then the commit fails: consumers act on something that never happened.

Outbox
------
The event is INSERTed into the service's ``outbox`` table in the *same* database
transaction as the business change, so both commit or neither does. A
background ``OutboxRelay`` copies committed rows to Redis Streams and marks
them published. If the relay crashes between XADD and marking the row, the row
is published again after restart: delivery is *at least once*, never zero.

Inbox
-----
Because delivery is at least once, every consumer must tolerate duplicates. It
INSERTs the event ID into ``processed_events`` in the same transaction as the
effects of handling the event. A redelivered event finds its ID already there
and is skipped: the effects happen *exactly once*, even though delivery is
at least once.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import Any

from redis.asyncio import Redis
from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    Identity,
    Index,
    MetaData,
    String,
    Table,
    Text,
    Uuid,
    func,
    insert,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from shared.events.envelope import EventEnvelope
from shared.utilities.database import Database

logger = logging.getLogger(__name__)

# The relay reports itself unhealthy when an event has waited longer than this.
MAX_HEALTHY_LAG_SECONDS = 60.0


def define_outbox_table(metadata: MetaData) -> Table:
    """The ``outbox`` table, added to a service's own metadata (and schema)."""
    return Table(
        "outbox",
        metadata,
        # Identity order = commit-ish order: the relay publishes oldest first.
        Column("id", BigInteger, Identity(always=True), primary_key=True),
        Column("event_id", Uuid, nullable=False, unique=True),
        Column("stream", String(100), nullable=False),
        Column("event_type", String(100), nullable=False),
        Column("envelope", Text, nullable=False),  # the exact JSON that is published
        Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        Column("published_at", DateTime(timezone=True), nullable=True),
        # Small partial index: the relay only ever looks for unpublished rows.
        Index("ix_outbox_unpublished", "id", postgresql_where=text("published_at IS NULL")),
    )


def define_processed_events_table(metadata: MetaData) -> Table:
    """The inbox: IDs of events this service has already handled."""
    return Table(
        "processed_events",
        metadata,
        Column("event_id", Uuid, primary_key=True),
        Column("event_type", String(100), nullable=False),
        Column("processed_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    )


async def add_to_outbox(
    session: AsyncSession, outbox: Table, stream: str, event: EventEnvelope
) -> None:
    """Queue an event inside the caller's transaction; it is published after COMMIT."""
    await session.execute(
        insert(outbox).values(
            event_id=event.event_id,
            stream=stream,
            event_type=event.event_type,
            envelope=event.model_dump_json(),
        )
    )


async def mark_processed(
    session: AsyncSession, processed_events: Table, event: EventEnvelope
) -> bool:
    """Record ``event`` as handled; False if it already was (a duplicate delivery).

    Call it first, inside the same transaction as the handler's effects. Two
    instances handling the same event at once serialise on the primary key: the
    second waits for the first to commit, then sees the row and gets False.
    """
    statement = (
        pg_insert(processed_events)
        .values(event_id=event.event_id, event_type=event.event_type)
        .on_conflict_do_nothing(index_elements=["event_id"])
        .returning(processed_events.c.event_id)
    )
    return (await session.execute(statement)).first() is not None


class OutboxRelay:
    """Background task: publishes committed outbox rows to Redis Streams, oldest first.

    Rows are claimed with ``FOR UPDATE SKIP LOCKED``, so several instances of a
    service can run relays side by side without publishing the same row twice
    in normal operation.
    """

    def __init__(
        self,
        database: Database,
        redis: Redis,
        outbox: Table,
        *,
        maxlen: int,
        batch_size: int = 100,
        poll_interval_s: float = 0.2,
    ) -> None:
        self._db = database
        self._redis = redis
        self._outbox = outbox
        self._maxlen = maxlen
        self._batch_size = batch_size
        self._poll_interval_s = poll_interval_s
        self._wake = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self.published = 0

    # -- lifecycle -----------------------------------------------------------------

    def start(self) -> asyncio.Task[None]:
        self._task = asyncio.create_task(self.run(), name="outbox-relay")
        return self._task

    async def stop(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._task

    def notify(self) -> None:
        """Publish now instead of at the next poll (call after a COMMIT that queued events)."""
        self._wake.set()

    async def run(self) -> None:
        backoff = 0.5
        while True:
            try:
                self._wake.clear()
                published = await self.publish_batch()
                backoff = 0.5
                if published >= self._batch_size:
                    continue  # more rows are probably waiting
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._wake.wait(), timeout=self._poll_interval_s)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                # Postgres or Redis unavailable: rows stay unpublished and are retried.
                logger.warning(
                    "outbox relay cannot publish; retrying",
                    extra={"error": f"{type(exc).__name__}: {exc}", "retry_in_s": backoff},
                )
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 5.0)

    # -- publishing ----------------------------------------------------------------

    async def publish_batch(self) -> int:
        outbox = self._outbox
        async with self._db.session_factory() as session, session.begin():
            rows = (
                await session.execute(
                    select(
                        outbox.c.id,
                        outbox.c.event_id,
                        outbox.c.stream,
                        outbox.c.event_type,
                        outbox.c.envelope,
                    )
                    .where(outbox.c.published_at.is_(None))
                    .order_by(outbox.c.id)
                    .limit(self._batch_size)
                    .with_for_update(skip_locked=True)
                )
            ).all()
            if not rows:
                return 0

            # One round trip for the whole batch; order within it is preserved.
            async with self._redis.pipeline(transaction=False) as pipe:
                for row in rows:
                    pipe.xadd(
                        row.stream,
                        {
                            "event_id": str(row.event_id),
                            "event_type": row.event_type,
                            "event": row.envelope,
                        },
                        maxlen=self._maxlen,
                        approximate=True,
                    )
                await pipe.execute()

            # A crash here (after XADD, before COMMIT) republishes these rows
            # later. That duplicate is exactly what consumers' inboxes absorb.
            await session.execute(
                update(outbox)
                .where(outbox.c.id.in_([row.id for row in rows]))
                .values(published_at=func.now())
            )
        self.published += len(rows)
        logger.debug("outbox rows published", extra={"count": len(rows)})
        return len(rows)

    # -- health ----------------------------------------------------------------------

    async def health(self) -> dict[str, Any]:
        if self._task is not None and self._task.done():
            raise RuntimeError("outbox relay has stopped")
        outbox = self._outbox
        async with self._db.engine.connect() as conn:
            pending, oldest_age = (
                await conn.execute(
                    select(
                        func.count(),
                        func.extract("epoch", func.now() - func.min(outbox.c.created_at)),
                    ).where(outbox.c.published_at.is_(None))
                )
            ).one()
        lag = float(oldest_age or 0.0)
        if lag > MAX_HEALTHY_LAG_SECONDS:
            raise RuntimeError(f"{pending} event(s) unpublished; oldest waited {lag:.0f}s")
        return {"pending": pending, "oldest_pending_s": round(lag, 2), "published": self.published}
