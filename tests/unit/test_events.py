import json
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from shared.events.bus import EventPublisher, PermanentEventError, StreamConsumer
from shared.events.diagnostics import PING_EVENT_TYPE, receipt_key, record_receipt
from shared.events.envelope import EventEnvelope
from shared.events.streams import dead_letter
from shared.utilities.logging_config import request_id_ctx
from tests.unit.fakes import FakeRedis


def make_event(**overrides) -> EventEnvelope:
    return EventEnvelope(event_type="payment.created", source="payment-service", **overrides)


def test_envelope_round_trips_through_stream_fields():
    event = make_event(payload={"amount": 100_000, "currency": "KRW"}, correlation_id="req-1")
    fields = event.to_stream_fields()
    assert fields["event_id"] == str(event.event_id)
    assert fields["event_type"] == "payment.created"
    assert EventEnvelope.from_stream_fields(fields) == event


def test_envelope_ids_are_unique_and_envelopes_immutable():
    first, second = make_event(), make_event()
    assert first.event_id != second.event_id
    with pytest.raises(ValidationError):
        first.event_type = "tampered"


async def test_publisher_appends_with_bounded_length():
    calls = {}

    class RecordingRedis:
        async def xadd(self, stream, fields, maxlen, approximate):
            calls.update(stream=stream, fields=fields, maxlen=maxlen, approximate=approximate)
            return "1-0"

    message_id = await EventPublisher(RecordingRedis(), maxlen=5000).publish("s", make_event())
    assert message_id == "1-0"
    assert calls["maxlen"] == 5000 and calls["approximate"] is True


def consumer_with(handler, redis: FakeRedis) -> StreamConsumer:
    return StreamConsumer(redis, stream="dfps.test", group="g", consumer="c", handler=handler)


async def test_successful_handler_acks_the_message():
    seen = []

    async def handler(event):
        seen.append(event.event_id)

    redis = FakeRedis()
    consumer = consumer_with(handler, redis)
    event = make_event()
    await consumer._process("1-0", event.to_stream_fields())

    assert seen == [event.event_id]
    assert redis.acked == [("dfps.test", "g", "1-0")]
    assert consumer.processed == 1


async def test_failing_handler_leaves_message_pending_for_retry():
    async def handler(_event):
        raise RuntimeError("database unavailable")

    redis = FakeRedis()
    consumer = consumer_with(handler, redis)
    await consumer._process("1-0", make_event().to_stream_fields())

    assert redis.acked == []  # not acknowledged -> stays in the pending entries list
    assert consumer.failed == 1


async def test_malformed_message_goes_to_dead_letter_stream_and_is_acked():
    async def handler(_event):
        raise AssertionError("handler must not run for a malformed message")

    redis = FakeRedis()
    consumer = consumer_with(handler, redis)
    await consumer._process("7-0", {"event": "{not json"})

    stream, fields = redis.added[0]
    assert stream == dead_letter("dfps.test")
    assert fields["dlq_source_id"] == "7-0"
    assert "unparseable" in fields["dlq_reason"]
    assert redis.acked == [("dfps.test", "g", "7-0")]
    assert consumer.dead_lettered == 1


async def test_permanent_handler_failure_is_dead_lettered_not_retried_forever():
    async def handler(_event):
        raise PermanentEventError("payment 42 does not exist")

    redis = FakeRedis()
    consumer = consumer_with(handler, redis)
    await consumer._process("9-0", make_event().to_stream_fields())

    stream, fields = redis.added[0]
    assert stream == dead_letter("dfps.test")
    assert "payment 42 does not exist" in fields["dlq_reason"]
    assert redis.acked == [("dfps.test", "g", "9-0")]
    assert consumer.failed == 0 and consumer.dead_lettered == 1


async def test_handler_runs_with_the_events_correlation_id_bound():
    seen = []

    async def handler(_event):
        seen.append(request_id_ctx.get())

    consumer = consumer_with(handler, FakeRedis())
    await consumer._process("1-0", make_event(correlation_id="req-7").to_stream_fields())

    assert seen == ["req-7"]
    assert request_id_ctx.get() is None  # restored afterwards


async def test_consumer_health_fails_before_first_poll():
    consumer = consumer_with(lambda e: None, FakeRedis())
    with pytest.raises(RuntimeError, match="not polled"):
        await consumer.health()


async def test_diagnostic_receipt_is_idempotent():
    redis = FakeRedis()
    event = EventEnvelope(
        event_type=PING_EVENT_TYPE,
        source="payment-service",
        occurred_at=datetime.now(UTC) - timedelta(milliseconds=5),
    )

    assert await record_receipt(redis, service="ledger-service", event=event) is True
    first = redis.hashes[receipt_key(str(event.event_id))]["ledger-service"]
    # Redelivery of the same event must not overwrite the first receipt.
    assert await record_receipt(redis, service="ledger-service", event=event) is False
    assert redis.hashes[receipt_key(str(event.event_id))]["ledger-service"] == first
    assert json.loads(first)["lag_ms"] >= 5


async def test_non_ping_events_are_ignored_by_diagnostics():
    redis = FakeRedis()
    assert await record_receipt(redis, service="ledger-service", event=make_event()) is False
    assert redis.hashes == {}
