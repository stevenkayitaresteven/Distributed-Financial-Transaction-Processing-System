"""StreamConsumer against a real Redis: groups, acknowledgement, retry and dead-lettering."""

import asyncio
import uuid

import pytest

from shared.events.bus import EventPublisher, StreamConsumer
from shared.events.envelope import EventEnvelope
from shared.events.streams import dead_letter


@pytest.fixture
async def stream(redis):
    name = f"dfps.test.{uuid.uuid4().hex[:8]}"
    yield name
    await redis.delete(name, dead_letter(name))


def make_event(n: int) -> EventEnvelope:
    return EventEnvelope(event_type="test.event", source="tests", payload={"n": n})


async def wait_for(predicate, within_s=5.0):
    deadline = asyncio.get_running_loop().time() + within_s
    while asyncio.get_running_loop().time() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.05)
    raise AssertionError("condition not met in time")


async def test_each_group_receives_every_event_exactly_once_on_success(redis, stream):
    received: dict[str, list[int]] = {"ledger": [], "risk": []}
    consumers = []
    for group in received:

        async def handler(event, group=group):
            received[group].append(event.payload["n"])

        consumers.append(
            StreamConsumer(
                redis,
                stream=stream,
                group=group,
                consumer=f"{group}-1",
                handler=handler,
                block_ms=100,
            )
        )
    for consumer in consumers:
        consumer.start()

    publisher = EventPublisher(redis)
    for n in range(5):
        await publisher.publish(stream, make_event(n))

    await wait_for(lambda: all(len(values) == 5 for values in received.values()))
    for consumer in consumers:
        await consumer.stop()
    assert received == {"ledger": [0, 1, 2, 3, 4], "risk": [0, 1, 2, 3, 4]}
    for group in received:
        pending = await redis.xpending(stream, group)
        assert pending["pending"] == 0


async def test_failed_message_is_retried_until_handler_succeeds(redis, stream):
    attempts = []

    async def flaky(event):
        attempts.append(event.event_id)
        if len(attempts) == 1:
            raise RuntimeError("transient database error")

    consumer = StreamConsumer(
        redis,
        stream=stream,
        group="ledger",
        consumer="ledger-1",
        handler=flaky,
        block_ms=100,
        pending_retry_interval_s=0.2,
    )
    consumer.start()
    event = make_event(1)
    await EventPublisher(redis).publish(stream, event)

    # First delivery fails (stays pending); XAUTOCLAIM re-delivers it.
    await wait_for(lambda: consumer.processed == 1)
    await consumer.stop()
    assert attempts == [event.event_id, event.event_id]
    assert consumer.failed == 1
    assert (await redis.xpending(stream, "ledger"))["pending"] == 0


async def test_message_from_crashed_instance_is_claimed_by_a_live_one(redis, stream):
    await redis.xgroup_create(stream, "risk", id="0", mkstream=True)
    await EventPublisher(redis).publish(stream, make_event(7))
    # Instance A reads the message and "crashes" before acknowledging it.
    await redis.xreadgroup("risk", "risk-A", {stream: ">"}, count=1)
    assert (await redis.xpending(stream, "risk"))["pending"] == 1

    handled = []

    async def handler(event):
        handled.append(event.payload["n"])

    survivor = StreamConsumer(
        redis,
        stream=stream,
        group="risk",
        consumer="risk-B",
        handler=handler,
        block_ms=100,
        pending_retry_interval_s=0.2,
    )
    await asyncio.sleep(0.25)  # let the message become idle long enough to claim
    survivor.start()
    await wait_for(lambda: handled == [7])
    await survivor.stop()
    assert (await redis.xpending(stream, "risk"))["pending"] == 0


async def test_unparseable_message_is_dead_lettered(redis, stream):
    async def handler(_event):
        raise AssertionError("must not be called")

    consumer = StreamConsumer(
        redis, stream=stream, group="notify", consumer="n-1", handler=handler, block_ms=100
    )
    consumer.start()
    await redis.xadd(stream, {"event": "{garbage"})
    await wait_for(lambda: consumer.dead_lettered == 1)
    await consumer.stop()

    entries = await redis.xrange(dead_letter(stream))
    assert len(entries) == 1
    assert entries[0][1]["event"] == "{garbage"
    assert (await redis.xpending(stream, "notify"))["pending"] == 0
