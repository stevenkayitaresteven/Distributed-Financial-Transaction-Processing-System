import asyncio
import time

from fastapi import FastAPI
from fastapi.testclient import TestClient

from shared.schemas.health import HealthStatus
from shared.utilities.health import build_health_router, evaluate_health, run_check


async def ok_check():
    return {"version": "16"}


async def failing_check():
    raise ConnectionRefusedError("connection refused")


async def slow_check():
    await asyncio.sleep(5)


async def test_run_check_reports_success_with_details():
    result = await run_check(ok_check, timeout_s=1)
    assert result.status == "ok"
    assert result.details == {"version": "16"}
    assert result.error is None
    assert result.latency_ms >= 0


async def test_run_check_captures_exceptions_instead_of_raising():
    result = await run_check(failing_check, timeout_s=1)
    assert result.status == "fail"
    assert result.error == "ConnectionRefusedError: connection refused"


async def test_run_check_times_out():
    started = time.perf_counter()
    result = await run_check(slow_check, timeout_s=0.05)
    assert result.status == "fail"
    assert "timed out" in result.error
    assert time.perf_counter() - started < 1


async def test_checks_run_concurrently_not_sequentially():
    async def sleepy():
        await asyncio.sleep(0.2)

    started = time.perf_counter()
    report = await evaluate_health(
        service="s",
        version="1",
        environment="test",
        checks={"a": sleepy, "b": sleepy, "c": sleepy},
        timeout_s=1,
    )
    assert report.status == HealthStatus.OK
    assert time.perf_counter() - started < 0.5


async def test_one_failing_dependency_makes_service_down():
    report = await evaluate_health(
        service="s",
        version="1",
        environment="test",
        checks={"postgres": ok_check, "redis": failing_check},
        timeout_s=1,
    )
    assert report.status == HealthStatus.DOWN
    assert report.dependencies["postgres"].status == "ok"
    assert report.dependencies["redis"].status == "fail"


def _client(checks):
    app = FastAPI()
    app.include_router(
        build_health_router(
            service="svc",
            version="9.9.9",
            environment="test",
            started_at=time.monotonic(),
            checks_provider=lambda: checks,
            timeout_s=1,
        )
    )
    return TestClient(app)


def test_liveness_ignores_dependencies():
    response = _client({"redis": failing_check}).get("/health/live")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.json()["version"] == "9.9.9"


def test_readiness_is_200_when_all_dependencies_ok():
    response = _client({"postgres": ok_check}).get("/health/ready")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_readiness_is_503_when_a_dependency_fails():
    response = _client({"postgres": ok_check, "redis": failing_check}).get("/health/ready")
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "down"
    assert body["dependencies"]["redis"]["error"].startswith("ConnectionRefusedError")
