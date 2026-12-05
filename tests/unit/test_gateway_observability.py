"""The gateway's operations views: event log merge/paging, filters and request metrics."""

import json
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from services.api_gateway.app import event_feed
from services.api_gateway.app.event_feed import (
    Subscriber,
    build_filter,
    entry_key,
    parse_entry,
    read_events,
)
from services.api_gateway.app.main import app
from services.api_gateway.app.metrics import RequestMetrics, percentile, route_group


def event_fields(event_type: str, correlation_id: str = "req-1", **payload) -> dict[str, str]:
    event_id = str(uuid4())
    envelope = {
        "event_id": event_id,
        "event_type": event_type,
        "event_version": 1,
        "source": "test",
        "occurred_at": "2026-12-05T09:00:00Z",
        "correlation_id": correlation_id,
        "payload": payload,
    }
    return {"event_id": event_id, "event_type": event_type, "event": json.dumps(envelope)}


class FakeStreams:
    """Just enough of XREVRANGE: ``max`` is "+" or an exclusive "(id", ``min`` is "-"."""

    def __init__(self, data: dict[str, list[tuple[str, dict[str, str]]]]) -> None:
        self.data = {
            key: sorted(entries, key=lambda e: entry_key(e[0])) for key, entries in data.items()
        }
        self.calls = 0

    async def xrevrange(self, stream, max="+", min="-", count=None):
        self.calls += 1
        entries = list(reversed(self.data.get(stream, [])))
        if max != "+":
            bound = entry_key(max.removeprefix("("))
            entries = [e for e in entries if entry_key(e[0]) < bound]
        return entries[:count]


def test_entries_are_ordered_by_time_then_sequence():
    assert entry_key("1700000000000-2") > entry_key("1700000000000-1")
    assert entry_key("1700000000001-0") > entry_key("1700000000000-9")


def test_parse_entry_accepts_events_and_skips_anything_else():
    event = parse_entry("dfps.payments", "1-0", event_fields("payment.created", payment_id="p1"))
    assert event is not None
    assert (event.stream, event.event_type, event.payload) == (
        "dfps.payments",
        "payment.created",
        {"payment_id": "p1"},
    )
    assert parse_entry("s", "1-0", None) is None
    assert parse_entry("s", "1-0", {"event": "not json"}) is None
    assert parse_entry("s", "1-0", {"event": json.dumps({"event_type": "x"})}) is None


def test_filters_follow_a_payment_or_an_account_through_every_service():
    created = parse_entry(
        "dfps.payments",
        "1-0",
        event_fields("payment.created", "req-9", payment_id="p1", source_account_id="a1"),
    )
    assert build_filter(None, None, None, None) is None
    assert build_filter(["payment.created"], None, None, None)(created)
    assert not build_filter(["payment.declined"], None, None, None)(created)
    assert build_filter(None, "req-9", None, None)(created)
    assert not build_filter(None, "req-other", None, None)(created)


async def test_streams_are_merged_newest_first_and_paged_with_a_cursor():
    redis = FakeStreams(
        {
            "dfps.payments": [
                ("100-0", event_fields("payment.created")),
                ("130-0", event_fields("payment.completed")),
            ],
            "dfps.ledger": [("120-0", event_fields("ledger.transaction.posted"))],
            "dfps.risk": [("110-0", event_fields("risk.assessed"))],
        }
    )
    keys = ["dfps.payments", "dfps.risk", "dfps.ledger"]

    first = await read_events(redis, keys, before=None, limit=3, matches=None)
    assert [e.event_type for e in first.items] == [
        "payment.completed",
        "ledger.transaction.posted",
        "risk.assessed",
    ]
    assert first.next_before == "110-0"

    rest = await read_events(redis, keys, before=first.next_before, limit=3, matches=None)
    assert [e.event_type for e in rest.items] == ["payment.created"]
    assert rest.next_before is None


async def test_a_bounded_scan_never_returns_events_out_of_order(monkeypatch):
    # A busy stream is cut off by the scan budget; a quiet one is read to its start.
    # Nothing older than where the busy stream stopped may be returned yet.
    monkeypatch.setattr(event_feed, "PAGE_SIZE", 2)
    monkeypatch.setattr(event_feed, "SCAN_BUDGET", 4)
    busy = [(f"{t}-0", event_fields("payment.created", "noise")) for t in range(200, 210)]
    quiet = [("150-0", event_fields("risk.assessed", "wanted"))]
    redis = FakeStreams({"dfps.payments": busy, "dfps.risk": quiet})

    matches = build_filter(None, "wanted", None, None)
    keys = ["dfps.payments", "dfps.risk"]
    page = await read_events(redis, keys, before=None, limit=10, matches=matches)
    assert page.items == []
    assert page.next_before == "206-0"  # the oldest busy entry examined: continue from here

    # A client follows the cursor until it finds events or the cursor runs out.
    cursors, found = [], []
    while page.next_before and not found:
        cursors.append(page.next_before)
        page = await read_events(redis, keys, before=page.next_before, limit=10, matches=matches)
        found = page.items
    assert cursors == ["206-0", "202-0"]
    assert [e.event_type for e in found] == ["risk.assessed"]
    assert page.next_before is None


def test_a_slow_subscriber_is_flagged_not_allowed_to_block_the_feed(monkeypatch):
    monkeypatch.setattr(event_feed, "SUBSCRIBER_QUEUE", 2)
    subscriber = Subscriber()
    event = parse_entry("dfps.payments", "1-0", event_fields("payment.created"))
    for _ in range(3):
        subscriber.offer(event)
    assert subscriber.overflowed
    assert subscriber.queue.qsize() == 2


def test_list_events_validates_its_cursor_and_stream_names():
    with TestClient(app) as client:
        assert client.get("/v1/events?before=not-an-id").status_code == 422
        assert client.get("/v1/events?stream=bogus").status_code == 422
        assert client.get("/v1/events?limit=501").status_code == 422


def test_live_feed_closes_cleanly_without_redis():
    with TestClient(app) as client, client.websocket_connect("/v1/events/live") as ws:
        message = ws.receive()
        assert message["type"] == "websocket.close"
        assert message["code"] == 1011


@pytest.mark.parametrize(
    ("path", "group", "internal"),
    [
        ("/v1/payments/abc", "payment-service", False),
        ("/v1/transfers", "payment-service", False),
        ("/v1/balances", "ledger-service", False),
        ("/v1/risk/summary", "risk-service", False),
        ("/v1/system/metrics", "api-gateway", True),
        ("/v1/events", "api-gateway", True),
        ("/health/ready", "api-gateway", True),
        ("/v1/unknown", "unrouted", False),
    ],
)
def test_requests_are_attributed_to_the_service_that_served_them(path, group, internal):
    assert route_group(path) == (group, internal)


def test_percentile_is_nearest_rank():
    values = sorted(float(v) for v in range(1, 101))
    assert percentile(values, 0.50) == 50.0
    assert percentile(values, 0.95) == 95.0
    assert percentile(values, 0.99) == 99.0
    assert percentile([], 0.5) is None


class Clock:
    def __init__(self, now: float) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def test_metrics_totals_exclude_monitoring_traffic():
    clock = Clock(1_000_000.0)
    metrics = RequestMetrics(clock=clock)
    clock.now += 60
    for duration in (10.0, 20.0, 30.0):
        metrics.record("/v1/payments", 201, duration)
    metrics.record("/v1/payments/x", 404, 5.0)
    metrics.record("/v1/accounts", 503, 100.0)
    for _ in range(50):
        metrics.record("/v1/system/metrics", 200, 1.0)

    snapshot = metrics.snapshot(60)
    totals = snapshot.totals
    assert totals.requests == 5
    assert (totals.server_errors, totals.client_errors) == (1, 1)
    assert totals.error_rate == 0.2
    assert totals.p95_ms == 100.0
    by_service = {s.service: s for s in snapshot.services}
    assert by_service["payment-service"].requests == 4
    assert by_service["api-gateway"].internal is True
    assert by_service["api-gateway"].requests == 50
    assert sum(point.requests for point in snapshot.series) == 5


def test_metrics_forget_buckets_older_than_retention():
    clock = Clock(2_000_000.0)
    metrics = RequestMetrics(clock=clock)
    metrics.record("/v1/payments", 200, 1.0)
    clock.now += 16 * 60
    metrics.record("/v1/payments", 200, 1.0)
    assert metrics.snapshot(900).totals.requests == 1
