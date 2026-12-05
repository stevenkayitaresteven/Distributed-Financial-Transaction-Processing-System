"""``GET /v1/system/availability``: an hour of health history for every component.

A background task probes each service's ``/health/ready`` every 10 seconds and
keeps the last 360 results (one hour) in memory. Each readiness report also
contains the service's own checks of PostgreSQL, Redis, its event consumers and
its outbox, so the shared infrastructure gets a history too: PostgreSQL is "up"
when every service that uses it can reach it.

Per gateway process, like the request metrics: an uptime monitor such as
Prometheus' blackbox exporter takes over in production.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import statistics
import time
from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

import httpx
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from services.api_gateway.app.config import GatewaySettings
from services.api_gateway.app.system_health import probe_service
from shared.schemas.health import DependencyHealth, HealthStatus, ServiceHealth
from shared.utilities.app_factory import ServiceRuntime, collect_checks, get_runtime
from shared.utilities.health import evaluate_health

logger = logging.getLogger(__name__)

INTERVAL_SECONDS = 10
HISTORY = 360  # one hour at 10 s
GATEWAY = "api-gateway"
# Shared infrastructure, as named in each service's readiness report.
INFRASTRUCTURE = {"postgres": "PostgreSQL", "redis": "Redis"}


@dataclass(frozen=True)
class Sample:
    round: int  # samples of one probe round share it
    at: float
    up: bool
    latency_ms: float
    # dependency name -> (ok, latency_ms) as this service saw it
    dependencies: dict[str, tuple[bool, float]]


class AvailabilitySample(BaseModel):
    t: datetime
    up: bool
    latency_ms: float


class ComponentAvailability(BaseModel):
    name: str
    label: str
    kind: Literal["service", "infrastructure"]
    status: Literal["ok", "down", "unknown"]
    availability_pct: float | None = Field(description="Share of probes that were up")
    samples: int
    latency_ms: float | None = Field(description="Latest probe")
    p95_latency_ms: float | None
    last_checked_at: datetime | None
    error: str | None = None
    dependencies: dict[str, DependencyHealth] = Field(
        default_factory=dict, description="Services only: the latest readiness report's checks"
    )
    history: list[AvailabilitySample]


class AvailabilityReport(BaseModel):
    interval_seconds: int
    window_seconds: int
    collecting_since: datetime
    components: list[ComponentAvailability]


def _p95(values: list[float]) -> float | None:
    if len(values) < 2:
        return round(values[0], 2) if values else None
    return round(statistics.quantiles(values, n=20, method="inclusive")[-1], 2)


def _availability(samples: list[Sample]) -> float | None:
    if not samples:
        return None
    return round(100 * sum(sample.up for sample in samples) / len(samples), 2)


class AvailabilityTracker:
    def __init__(self, runtime: ServiceRuntime) -> None:
        self._runtime = runtime
        self._history: dict[str, deque[Sample]] = {}
        self._latest: dict[str, ServiceHealth | None] = {}
        self._errors: dict[str, str | None] = {}
        self._task: asyncio.Task[None] | None = None
        self._client: httpx.AsyncClient | None = None
        self._round = 0
        self.started_at = time.time()

    def start(self) -> None:
        # Its own small pool: probes never queue behind proxied client traffic.
        self._client = httpx.AsyncClient(
            limits=httpx.Limits(max_connections=20), follow_redirects=False, trust_env=False
        )
        self._task = asyncio.create_task(self._run(), name="availability-tracker")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        if self._client is not None:
            await self._client.aclose()

    async def _run(self) -> None:
        while True:
            started = time.monotonic()
            try:
                await self.probe_all()
            except asyncio.CancelledError:
                raise
            except Exception:  # never let one bad round stop the history
                logger.exception("availability probe round failed")
            await asyncio.sleep(max(0.0, INTERVAL_SECONDS - (time.monotonic() - started)))

    def _record(
        self,
        name: str,
        *,
        at: float,
        up: bool,
        latency_ms: float,
        report: ServiceHealth | None,
        error: str | None,
    ) -> None:
        dependencies = (
            {
                dep: (check.status == "ok", check.latency_ms)
                for dep, check in report.dependencies.items()
            }
            if report is not None
            else {}
        )
        self._history.setdefault(name, deque(maxlen=HISTORY)).append(
            Sample(
                round=self._round, at=at, up=up, latency_ms=latency_ms, dependencies=dependencies
            )
        )
        self._latest[name] = report
        self._errors[name] = error

    async def probe_all(self) -> None:
        settings: GatewaySettings = self._runtime.settings  # type: ignore[assignment]
        assert self._client is not None, "start() first"
        client = self._client
        services = settings.service_urls()
        timeout = settings.health_check_timeout_seconds + 1.0
        started = time.perf_counter()
        gateway, *probes = await asyncio.gather(
            evaluate_health(
                service=settings.service_name,
                version=settings.service_version,
                environment=settings.environment,
                checks=collect_checks(self._runtime, {}),
                timeout_s=settings.health_check_timeout_seconds,
            ),
            *(probe_service(client, url, timeout) for url in services.values()),
        )
        self._round += 1
        at = time.time()
        self._record(
            GATEWAY,
            at=at,
            up=gateway.status == HealthStatus.OK,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            report=gateway,
            error=None,
        )
        for name, probe in zip(services, probes, strict=True):
            self._record(
                name,
                at=at,
                up=probe.status == HealthStatus.OK,
                latency_ms=probe.latency_ms,
                report=probe.report,
                error=probe.error,
            )

    def _service(self, name: str) -> ComponentAvailability:
        samples = list(self._history.get(name, ()))
        latest = samples[-1] if samples else None
        report = self._latest.get(name)
        return ComponentAvailability(
            name=name,
            label=name,
            kind="service",
            status="unknown" if latest is None else ("ok" if latest.up else "down"),
            availability_pct=_availability(samples),
            samples=len(samples),
            latency_ms=latest.latency_ms if latest else None,
            p95_latency_ms=_p95([sample.latency_ms for sample in samples]),
            last_checked_at=datetime.fromtimestamp(latest.at, UTC) if latest else None,
            error=self._errors.get(name),
            dependencies=report.dependencies if report is not None else {},
            history=[
                AvailabilitySample(
                    t=datetime.fromtimestamp(sample.at, UTC),
                    up=sample.up,
                    latency_ms=sample.latency_ms,
                )
                for sample in samples
            ],
        )

    def _infrastructure(self, dependency: str, label: str) -> ComponentAvailability:
        """One round's view = every service that checks this dependency, combined."""
        rounds: dict[int, tuple[float, list[tuple[bool, float]]]] = {}
        for samples in self._history.values():
            for sample in samples:
                if dependency in sample.dependencies:
                    _, views = rounds.setdefault(sample.round, (sample.at, []))
                    views.append(sample.dependencies[dependency])
        combined = [
            Sample(
                round=number,
                at=at,
                up=all(ok for ok, _ in views),
                latency_ms=round(statistics.median(latency for _, latency in views), 2),
                dependencies={},
            )
            for number, (at, views) in sorted(rounds.items())
        ][-HISTORY:]
        latest = combined[-1] if combined else None
        return ComponentAvailability(
            name=dependency,
            label=label,
            kind="infrastructure",
            status="unknown" if latest is None else ("ok" if latest.up else "down"),
            availability_pct=_availability(combined),
            samples=len(combined),
            latency_ms=latest.latency_ms if latest else None,
            p95_latency_ms=_p95([sample.latency_ms for sample in combined]),
            last_checked_at=datetime.fromtimestamp(latest.at, UTC) if latest else None,
            history=[
                AvailabilitySample(
                    t=datetime.fromtimestamp(sample.at, UTC),
                    up=sample.up,
                    latency_ms=sample.latency_ms,
                )
                for sample in combined
            ],
        )

    def report(self) -> AvailabilityReport:
        settings: GatewaySettings = self._runtime.settings  # type: ignore[assignment]
        names = [GATEWAY, *settings.service_urls()]
        return AvailabilityReport(
            interval_seconds=INTERVAL_SECONDS,
            window_seconds=INTERVAL_SECONDS * HISTORY,
            collecting_since=datetime.fromtimestamp(self.started_at, UTC),
            components=[
                *(self._service(name) for name in names),
                *(self._infrastructure(dep, label) for dep, label in INFRASTRUCTURE.items()),
            ],
        )


router = APIRouter(prefix="/v1/system", tags=["system"])


@router.get("/availability", response_model=AvailabilityReport)
async def availability(runtime: ServiceRuntime = Depends(get_runtime)) -> AvailabilityReport:
    tracker: AvailabilityTracker = runtime.resources["availability"]
    return tracker.report()
