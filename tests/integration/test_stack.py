"""End-to-end checks through the API gateway."""

import time
import uuid

EXPECTED_SERVICES = {
    "account-service",
    "payment-service",
    "ledger-service",
    "risk-service",
    "settlement-service",
    "notification-service",
    "exchange-service",
}


def test_every_service_and_dependency_is_healthy(gateway):
    response = gateway.get("/health/system")
    body = response.json()
    assert response.status_code == 200, body
    assert body["status"] == "ok"
    assert set(body["services"]) == EXPECTED_SERVICES
    for name, probe in body["services"].items():
        deps = probe["report"]["dependencies"]
        assert deps["postgres"]["status"] == "ok", name
        assert deps["redis"]["status"] == "ok", name


def test_account_is_persisted_and_readable(gateway):
    owner = f"it-{uuid.uuid4().hex[:8]}"
    created = gateway.post("/v1/accounts", json={"owner_name": owner, "currency": "krw"})
    assert created.status_code == 201, created.text
    account = created.json()
    assert account["currency"] == "KRW"
    assert account["status"] == "ACTIVE"

    fetched = gateway.get(f"/v1/accounts/{account['id']}")
    assert fetched.status_code == 200
    assert fetched.json() == account


def test_accounts_are_listed_with_pagination(gateway):
    for _ in range(2):
        gateway.post("/v1/accounts", json={"owner_name": f"page-{uuid.uuid4().hex[:6]}"})
    page = gateway.get("/v1/accounts", params={"limit": 2, "offset": 0}).json()
    assert page["limit"] == 2
    assert len(page["items"]) == 2


def test_database_constraints_and_validation(gateway):
    assert (
        gateway.post("/v1/accounts", json={"owner_name": "x", "currency": "XYZ"}).status_code == 422
    )
    assert gateway.post("/v1/accounts", json={"owner_name": "   "}).status_code == 422
    assert gateway.get(f"/v1/accounts/{uuid.uuid4()}").status_code == 404
    assert gateway.get("/v1/accounts/not-a-uuid").status_code == 422


def test_event_fans_out_to_every_consumer_group(gateway):
    published = gateway.post("/v1/diagnostics/events")
    assert published.status_code == 202
    event_id = published.json()["event_id"]

    deadline = time.monotonic() + 10
    receipts = {}
    while time.monotonic() < deadline:
        receipts = gateway.get(f"/v1/diagnostics/events/{event_id}").json()
        if receipts["complete"]:
            break
        time.sleep(0.1)
    assert receipts["complete"], receipts
    assert set(receipts["received_by"]) == {
        "ledger-service",
        "risk-service",
        "notification-service",
    }
