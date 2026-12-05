"""``GET /health/system``: one view of the whole platform's health.

The gateway probes every service's ``/health/ready`` concurrently. Each service
in turn checks its own PostgreSQL schema, Redis and event consumers. A single
request therefore exercises gateway -> service -> {Postgres, Redis} for the
whole fleet.
"""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime

import httpx
from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from services.api_gateway.app.config import GatewaySettings
from shared.schemas.health import HealthStatus, ServiceHealth, ServiceProbe, SystemHealth
from shared.utilities.app_factory import ServiceRuntime, collect_checks, get_runtime
from shared.utilities.health import evaluate_health

router = APIRouter(prefix="/health", tags=["health"])


async def probe_service(client: httpx.AsyncClient, url: str, timeout_s: float) -> ServiceProbe:
    started = time.perf_counter()
    try:
        response = await client.get(f"{url}/health/ready", timeout=timeout_s)
    except httpx.HTTPError as exc:
        return ServiceProbe(
            url=url,
            status=HealthStatus.DOWN,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            error=f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__,
        )
    latency_ms = round((time.perf_counter() - started) * 1000, 2)

    report: ServiceHealth | None = None
    error: str | None = None
    try:
        report = ServiceHealth.model_validate(response.json())
    except ValueError:
        error = "response is not a valid health report"

    healthy = (
        response.status_code == 200 and report is not None and report.status == HealthStatus.OK
    )
    return ServiceProbe(
        url=url,
        status=HealthStatus.OK if healthy else HealthStatus.DOWN,
        http_status=response.status_code,
        latency_ms=latency_ms,
        report=report,
        error=error,
    )


def overall_status(statuses: list[HealthStatus]) -> HealthStatus:
    if all(status == HealthStatus.OK for status in statuses):
        return HealthStatus.OK
    if all(status == HealthStatus.DOWN for status in statuses):
        return HealthStatus.DOWN
    return HealthStatus.DEGRADED


@router.get(
    "/system",
    response_model=SystemHealth,
    responses={503: {"model": SystemHealth, "description": "At least one service is down"}},
)
async def system_health(runtime: ServiceRuntime = Depends(get_runtime)) -> JSONResponse:
    settings: GatewaySettings = runtime.settings  # type: ignore[assignment]
    client: httpx.AsyncClient = runtime.resources["http"]
    # Give each service time to run its own dependency checks.
    probe_timeout = settings.health_check_timeout_seconds + 1.0

    services = settings.service_urls()
    gateway_report, *probes = await asyncio.gather(
        evaluate_health(
            service=settings.service_name,
            version=settings.service_version,
            environment=settings.environment,
            checks=collect_checks(runtime, {}),
            timeout_s=settings.health_check_timeout_seconds,
        ),
        *(probe_service(client, url, probe_timeout) for url in services.values()),
    )
    report = SystemHealth(
        status=overall_status([gateway_report.status, *(probe.status for probe in probes)]),
        checked_at=datetime.now(UTC),
        gateway=gateway_report,
        services=dict(zip(services, probes, strict=True)),
    )
    status_code = 200 if report.status == HealthStatus.OK else 503
    return JSONResponse(report.model_dump(mode="json"), status_code=status_code)
