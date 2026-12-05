"""Liveness and readiness endpoints shared by every service.

* ``GET /health/live``: the process is up and serving HTTP. Orchestrators
  restart the container when this fails. It never checks dependencies: a
  Postgres outage must not make every service restart in a loop.
* ``GET /health/ready``: every dependency this instance needs (Postgres,
  Redis, event consumers...) answers within a timeout. Returns 503 otherwise,
  so load balancers stop routing traffic here until it recovers.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from shared.schemas.health import DependencyHealth, HealthStatus, LivenessReport, ServiceHealth

HealthCheck = Callable[[], Awaitable[dict[str, Any] | None]]


async def run_check(check: HealthCheck, timeout_s: float) -> DependencyHealth:
    started = time.perf_counter()
    try:
        details = await asyncio.wait_for(check(), timeout=timeout_s)
        status, error = "ok", None
    except TimeoutError:
        details, status, error = None, "fail", f"timed out after {timeout_s:g}s"
    except Exception as exc:  # a health check reports failures; it never raises them
        details, status, error = None, "fail", f"{type(exc).__name__}: {exc}"
    latency_ms = round((time.perf_counter() - started) * 1000, 2)
    return DependencyHealth(
        status=status, latency_ms=latency_ms, details=details or {}, error=error
    )


async def evaluate_health(
    *,
    service: str,
    version: str,
    environment: str,
    checks: Mapping[str, HealthCheck],
    timeout_s: float,
) -> ServiceHealth:
    names = list(checks)
    results = await asyncio.gather(*(run_check(checks[name], timeout_s) for name in names))
    dependencies = dict(zip(names, results, strict=True))
    healthy = all(result.status == "ok" for result in results)
    return ServiceHealth(
        service=service,
        version=version,
        environment=environment,
        status=HealthStatus.OK if healthy else HealthStatus.DOWN,
        checked_at=datetime.now(UTC),
        dependencies=dependencies,
    )


def build_health_router(
    *,
    service: str,
    version: str,
    environment: str,
    started_at: float,
    checks_provider: Callable[[], Mapping[str, HealthCheck]],
    timeout_s: float,
) -> APIRouter:
    router = APIRouter(prefix="/health", tags=["health"])

    @router.get("/live", response_model=LivenessReport)
    async def live() -> LivenessReport:
        return LivenessReport(
            service=service,
            version=version,
            uptime_seconds=round(time.monotonic() - started_at, 3),
        )

    @router.get(
        "/ready",
        response_model=ServiceHealth,
        responses={503: {"model": ServiceHealth, "description": "A dependency is unavailable"}},
    )
    async def ready() -> JSONResponse:
        report = await evaluate_health(
            service=service,
            version=version,
            environment=environment,
            checks=checks_provider(),
            timeout_s=timeout_s,
        )
        status_code = 200 if report.status == HealthStatus.OK else 503
        return JSONResponse(report.model_dump(mode="json"), status_code=status_code)

    return router
