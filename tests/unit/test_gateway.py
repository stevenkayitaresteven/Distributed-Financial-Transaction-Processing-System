"""API gateway behaviour, with every downstream service replaced by httpx.MockTransport."""

from datetime import UTC, datetime

import httpx
import pytest

from services.api_gateway.app.main import app
from services.api_gateway.app.system_health import overall_status
from shared.schemas.health import HealthStatus
from tests.unit.owner_fakes import owner_client

ACCOUNT_URL = "http://localhost:8001"


@pytest.fixture
def gateway():
    with owner_client() as client:
        yield client


def use_upstream(handler) -> None:
    app.state.runtime.resources["http"] = httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_forwards_method_path_query_body_and_request_id(gateway):
    captured = {}

    def upstream(request: httpx.Request) -> httpx.Response:
        captured.update(
            url=str(request.url),
            method=request.method,
            body=request.content,
            request_id=request.headers.get("x-request-id"),
        )
        return httpx.Response(201, json={"id": "acc-1"}, headers={"location": "/v1/accounts/acc-1"})

    use_upstream(upstream)
    response = gateway.post(
        "/v1/accounts?dry_run=1",
        json={"owner_name": "Account A"},
        headers={"X-Request-ID": "req-42"},
    )

    assert response.status_code == 201
    assert response.json() == {"id": "acc-1"}
    assert response.headers["location"] == "/v1/accounts/acc-1"
    assert response.headers["x-upstream-service"] == "account-service"
    assert response.headers["x-request-id"] == "req-42"
    assert captured == {
        "url": f"{ACCOUNT_URL}/v1/accounts?dry_run=1",
        "method": "POST",
        "body": b'{"owner_name":"Account A"}',
        "request_id": "req-42",
    }


def test_upstream_errors_are_passed_through_unchanged(gateway):
    use_upstream(lambda request: httpx.Response(404, json={"detail": "account x not found"}))
    response = gateway.get("/v1/accounts/x")
    assert response.status_code == 404
    assert response.json() == {"detail": "account x not found"}


def test_unknown_resource_is_404_without_calling_any_service(gateway):
    def upstream(_request):
        raise AssertionError("no service should be called")

    use_upstream(upstream)
    response = gateway.get("/v1/unknown/thing")
    assert response.status_code == 404
    assert "no route" in response.json()["detail"]


@pytest.mark.parametrize(
    ("path", "service", "upstream"),
    [
        ("/v1/transfers", "payment-service", "http://localhost:8002"),
        ("/v1/deposits", "payment-service", "http://localhost:8002"),
        ("/v1/payments/p-1", "payment-service", "http://localhost:8002"),
        ("/v1/balances/a-1", "ledger-service", "http://localhost:8003"),
        ("/v1/ledger/trial-balance", "ledger-service", "http://localhost:8003"),
        ("/v1/notifications?account_id=a-1", "notification-service", "http://localhost:8006"),
        ("/v1/exchange/status", "exchange-service", "http://localhost:8007"),
    ],
)
def test_phase_2_resources_are_routed_to_their_owner(gateway, path, service, upstream):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["key"] = request.headers.get("idempotency-key")
        return httpx.Response(200, json={}, headers={"Idempotent-Replayed": "true"})

    use_upstream(handler)
    response = gateway.get(path, headers={"Idempotency-Key": "key-1"})

    assert response.headers["x-upstream-service"] == service
    assert seen["url"] == f"{upstream}{path}"
    # Idempotency headers pass through the gateway in both directions.
    assert seen["key"] == "key-1"
    assert response.headers["idempotent-replayed"] == "true"


def test_path_traversal_is_rejected(gateway):
    use_upstream(lambda request: httpx.Response(200))
    response = gateway.get("/v1/accounts/%2E%2E/%2E%2E/health/ready")
    assert response.status_code == 400


def test_unreachable_service_is_502(gateway):
    def upstream(request):
        raise httpx.ConnectError("connection refused", request=request)

    use_upstream(upstream)
    response = gateway.get("/v1/accounts")
    assert response.status_code == 502
    assert response.json()["detail"] == "account-service is unavailable"


def test_slow_service_is_504(gateway):
    def upstream(request):
        raise httpx.ReadTimeout("read timed out", request=request)

    use_upstream(upstream)
    assert gateway.get("/v1/accounts").status_code == 504


def _health_report(service: str, status: str) -> dict:
    return {
        "service": service,
        "version": "0.1.0",
        "environment": "test",
        "status": status,
        "checked_at": datetime.now(UTC).isoformat(),
        "dependencies": {},
    }


def test_system_health_is_degraded_when_some_services_are_down(gateway):
    def upstream(request: httpx.Request) -> httpx.Response:
        port = request.url.port
        if port == 8003:  # ledger: up, but its database is not
            return httpx.Response(503, json=_health_report("ledger-service", "down"))
        if port == 8006:  # notification: container not running
            raise httpx.ConnectError("connection refused", request=request)
        return httpx.Response(200, json=_health_report(f"svc-{port}", "ok"))

    use_upstream(upstream)
    response = gateway.get("/health/system")

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "degraded"
    assert body["services"]["account-service"]["status"] == "ok"
    assert body["services"]["ledger-service"]["http_status"] == 503
    assert body["services"]["notification-service"]["status"] == "down"
    assert "ConnectError" in body["services"]["notification-service"]["error"]


def test_system_health_is_ok_when_everything_is_ok(gateway):
    use_upstream(lambda request: httpx.Response(200, json=_health_report("svc", "ok")))
    response = gateway.get("/health/system")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


@pytest.mark.parametrize(
    ("statuses", "expected"),
    [
        (["ok", "ok"], HealthStatus.OK),
        (["ok", "down"], HealthStatus.DEGRADED),
        (["down", "down"], HealthStatus.DOWN),
    ],
)
def test_overall_status(statuses, expected):
    assert overall_status([HealthStatus(s) for s in statuses]) == expected
