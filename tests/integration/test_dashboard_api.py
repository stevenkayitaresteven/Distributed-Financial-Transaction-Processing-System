"""The read APIs behind the dashboard, against the live stack.

One transfer is followed through every view the dashboard offers: the event log
(its journey across services), the live WebSocket feed, payment statistics,
the risk score, and the gateway's own operational reports.
"""

from __future__ import annotations

import json
import threading
import time
import uuid

import httpx
import pytest
from websockets.sync.client import connect

from scripts.owner_token import auth_headers
from tests.integration.conftest import GATEWAY_URL
from tests.integration.test_payments import (
    deposit,
    key,
    open_account,
    transfer_body,
    wait_until_decided,
)

JOURNEY = [
    "payment.created",
    "risk.assessed",
    "ledger.transaction.posted",
    "payment.completed",
    "notification.sent",
    "notification.sent",
]


def send_transfer(gateway: httpx.Client, amount: int, funded: int = 10_000_000) -> dict:
    source, destination = open_account(gateway), open_account(gateway)
    deposit(gateway, source, funded)
    response = gateway.post(
        "/v1/transfers", json=transfer_body(source, destination, amount), headers=key()
    )
    assert response.status_code == 202, response.text
    payment = wait_until_decided(gateway, response.json()["id"])
    assert payment["status"] == "COMPLETED", payment
    return payment


def events_for(gateway: httpx.Client, payment_id: str, expected: int) -> list[dict]:
    """The payment's events, oldest first, once all of them are on the bus."""
    deadline = time.monotonic() + 10
    while True:
        response = gateway.get("/v1/events", params={"payment_id": payment_id})
        assert response.status_code == 200, response.text
        items = response.json()["items"]
        if len(items) >= expected or time.monotonic() > deadline:
            return list(reversed(items))  # the API pages newest first
        time.sleep(0.1)


def test_event_log_shows_a_transfer_crossing_every_service(gateway: httpx.Client):
    payment = send_transfer(gateway, 25_000)
    events = events_for(gateway, payment["id"], expected=len(JOURNEY))

    # Risk scores in parallel with the ledger, so compare as a multiset and pin
    # the order only where the protocol guarantees it, by each event's stream
    # time (ms): entries on different streams can share a millisecond.
    types = [event["event_type"] for event in events]
    assert sorted(types) == sorted(JOURNEY), types
    at = {}
    for event in events:
        at.setdefault(event["event_type"], int(event["id"].split("-")[0]))
    assert at["payment.created"] <= at["risk.assessed"]
    assert at["payment.created"] <= at["ledger.transaction.posted"]
    assert at["ledger.transaction.posted"] <= at["payment.completed"]
    assert at["payment.completed"] <= at["notification.sent"]

    # One request, one correlation ID, from the gateway to the last notification.
    assert len({event["correlation_id"] for event in events}) == 1
    sources = {event["event_type"]: event["source"] for event in events}
    assert sources["risk.assessed"] == "risk-service"
    assert sources["ledger.transaction.posted"] == "ledger-service"
    assert sources["notification.sent"] == "notification-service"


def test_event_log_filters_and_pages_with_a_cursor(gateway: httpx.Client):
    first = gateway.get("/v1/events", params={"stream": "payments", "limit": 3})
    assert first.status_code == 200, first.text
    page = first.json()
    assert 0 < len(page["items"]) <= 3
    assert {item["stream"] for item in page["items"]} == {"dfps.payments"}
    if page["next_before"]:
        older = gateway.get(
            "/v1/events", params={"stream": "payments", "limit": 3, "before": page["next_before"]}
        ).json()
        newest_older = older["items"][0]["id"] if older["items"] else None
        assert newest_older is None or newest_older not in {i["id"] for i in page["items"]}

    assert gateway.get("/v1/events", params={"stream": "nope"}).status_code == 422


def test_live_feed_pushes_a_new_payment_as_it_happens(gateway: httpx.Client):
    url = GATEWAY_URL.replace("http", "ws", 1) + "/v1/events/live"
    # Every event is kept: payment.created can arrive before the POST below
    # returns the payment's id, so filtering as they arrive would drop it.
    received: list[dict] = []
    ready = threading.Event()
    target: dict[str, str] = {}

    with connect(url, additional_headers=auth_headers(), open_timeout=5, proxy=None) as socket:
        hello = json.loads(socket.recv(timeout=5))
        assert hello["type"] == "hello"
        assert "payments" in hello["streams"]

        def listen() -> None:
            ready.set()
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                try:
                    message = json.loads(socket.recv(timeout=1))
                except TimeoutError:
                    continue
                if message["type"] != "event":
                    continue
                event = message["event"]
                received.append(event)
                completed = event["event_type"] == "payment.completed"
                if completed and event["payload"].get("payment_id") == target.get("id"):
                    return

        listener = threading.Thread(target=listen)
        listener.start()
        ready.wait(5)
        source, destination = open_account(gateway), open_account(gateway)
        deposit(gateway, source, 50_000)
        response = gateway.post(
            "/v1/transfers", json=transfer_body(source, destination, 1_000), headers=key()
        )
        assert response.status_code == 202, response.text
        target["id"] = response.json()["id"]
        listener.join(20)

    types = [
        event["event_type"]
        for event in received
        if event["payload"].get("payment_id") == target["id"]
    ]
    assert "payment.created" in types, types
    assert "payment.completed" in types, types


def test_payment_stats_count_a_new_transfer(gateway: httpx.Client):
    def completed_transfers() -> int:
        stats = gateway.get("/v1/payments/stats", params={"window_hours": 1, "bucket": "minute"})
        assert stats.status_code == 200, stats.text
        return sum(
            row["payments"]
            for row in stats.json()["window_totals"]
            if row["kind"] == "TRANSFER" and row["status"] == "COMPLETED"
        )

    before = completed_transfers()
    send_transfer(gateway, 3_000)
    assert completed_transfers() >= before + 1

    stats = gateway.get("/v1/payments/stats", params={"window_hours": 1, "bucket": "minute"}).json()
    assert stats["bucket"] == "minute"
    assert stats["latency"]["samples"] >= 1
    assert stats["latency"]["p50_ms"] is not None
    assert gateway.get("/v1/payments/stats", params={"bucket": "week"}).status_code == 422


def test_risk_engine_scores_every_payment_and_flags_large_amounts(gateway: httpx.Client):
    small = send_transfer(gateway, 5_000)
    large = send_transfer(gateway, 5_000_000)

    def assessment(payment_id: str) -> dict:
        deadline = time.monotonic() + 10
        while True:
            response = gateway.get(f"/v1/risk/assessments/{payment_id}")
            if response.status_code == 200 or time.monotonic() > deadline:
                assert response.status_code == 200, response.text
                return response.json()
            time.sleep(0.1)

    low, high = assessment(small["id"]), assessment(large["id"])
    assert low["level"] == "LOW" and low["score"] == 0
    assert "LARGE_AMOUNT" in {rule["code"] for rule in high["rules"]}
    assert high["score"] > low["score"]
    assert high["level"] in {"MEDIUM", "HIGH"}
    # Shadow mode: scored, never blocked.
    assert gateway.get(f"/v1/payments/{large['id']}").json()["status"] == "COMPLETED"
    assert gateway.get(f"/v1/risk/assessments/{uuid.uuid4()}").status_code == 404


@pytest.mark.parametrize(
    ("path", "fields"),
    [
        ("/v1/system/metrics", {"totals", "series", "services", "window_seconds"}),
        ("/v1/system/streams", {"streams", "totals", "checked_at"}),
        ("/v1/system/availability", {"components", "interval_seconds", "window_seconds"}),
        ("/health/system", {"status", "gateway"}),
    ],
)
def test_operational_reports_answer(gateway: httpx.Client, path: str, fields: set[str]):
    response = gateway.get(path)
    assert response.status_code == 200, response.text
    assert fields <= set(response.json())


def test_every_business_stream_is_reported_with_its_consumers(gateway: httpx.Client):
    report = gateway.get("/v1/system/streams").json()
    names = {stream["name"] for stream in report["streams"]}
    assert {"payments", "ledger", "risk", "notifications"} <= names
    payments = next(s for s in report["streams"] if s["name"] == "payments")
    assert payments["length"] > 0
