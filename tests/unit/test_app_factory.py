from fastapi import APIRouter
from fastapi.testclient import TestClient

from shared.utilities.app_factory import create_service_app
from shared.utilities.config import ServiceSettings


def make_client(**app_kwargs) -> TestClient:
    settings = ServiceSettings(service_name="test-service", database_url=None, redis_url=None)
    return TestClient(create_service_app(settings, title="Test", **app_kwargs))


def test_service_without_dependencies_is_ready():
    with make_client() as client:
        response = client.get("/health/ready")
    assert response.status_code == 200
    assert response.json()["service"] == "test-service"
    assert response.json()["dependencies"] == {}


def test_extra_checks_are_included_in_readiness():
    async def broken():
        raise RuntimeError("model not loaded")

    with make_client(extra_checks={"fraud-model": lambda runtime: broken}) as client:
        response = client.get("/health/ready")
    assert response.status_code == 503
    assert (
        response.json()["dependencies"]["fraud-model"]["error"] == "RuntimeError: model not loaded"
    )


def test_request_id_is_echoed_when_valid():
    with make_client() as client:
        response = client.get("/health/live", headers={"X-Request-ID": "abc-123"})
    assert response.headers["X-Request-ID"] == "abc-123"


def test_unsafe_request_id_is_replaced():
    with make_client() as client:
        response = client.get("/health/live", headers={"X-Request-ID": "bad id\nInjected: log"})
    generated = response.headers["X-Request-ID"]
    assert generated != "bad id\nInjected: log"
    assert len(generated) == 32


def test_unhandled_errors_return_json_500_with_request_id():
    router = APIRouter()

    @router.get("/boom")
    async def boom():
        raise ValueError("secret internal detail")

    with make_client(routers=[router]) as client:
        response = client.get("/boom", headers={"X-Request-ID": "req-500"})
    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error", "request_id": "req-500"}
    assert "secret" not in response.text
    assert response.headers["X-Request-ID"] == "req-500"


def test_lifecycle_hooks_run():
    calls = []

    async def startup(runtime):
        calls.append(("start", runtime.settings.service_name))

    async def shutdown(runtime):
        calls.append(("stop", runtime.settings.service_name))

    with make_client(on_startup=startup, on_shutdown=shutdown):
        assert calls == [("start", "test-service")]
    assert calls[-1] == ("stop", "test-service")


def test_dependency_outage_is_503_with_retry_after_not_500():
    router = APIRouter()

    @router.get("/accounts")
    async def accounts():
        raise ConnectionRefusedError("[Errno 111] connect call failed ('postgres', 5432)")

    with make_client(routers=[router]) as client:
        response = client.get("/accounts", headers={"X-Request-ID": "req-503"})
    assert response.status_code == 503
    assert response.headers["Retry-After"] == "5"
    assert response.json() == {"detail": "Service temporarily unavailable", "request_id": "req-503"}
    assert "postgres" not in response.text  # internals are never exposed
