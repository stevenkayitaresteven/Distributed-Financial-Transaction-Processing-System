"""Request metrics at the edge: throughput, error rate and latency per service.

Every request passes through the gateway, so timing it here measures what
clients experience (gateway + service + database), per upstream service.

Kept in memory, in 10-second buckets for the last 15 minutes, per gateway
process. That is enough for the dashboard; a Prometheus exporter replaces it
when the platform runs more than one gateway instance.
"""

from __future__ import annotations

import math
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from services.api_gateway.app.proxy import ROUTE_TABLE
from shared.utilities.app_factory import ServiceRuntime, get_runtime

BUCKET_SECONDS = 10
RETENTION_SECONDS = 15 * 60
MAX_SAMPLES_PER_BUCKET = 5_000  # latency samples kept per service per bucket

GATEWAY = "api-gateway"
# Gateway-local endpoints: the dashboard's own polling and health probes.
# Reported, but kept out of the platform totals so monitoring never inflates them.
_LOCAL_RESOURCES = frozenset({"system", "events"})


def route_group(path: str) -> tuple[str, bool]:
    """``(group, internal)`` for a request path."""
    parts = path.split("/", 3)
    if len(parts) >= 3 and parts[1] == "v1":
        resource = parts[2]
        if resource in ROUTE_TABLE:
            return ROUTE_TABLE[resource], False
        if resource in _LOCAL_RESOURCES:
            return GATEWAY, True
        return "unrouted", False
    return GATEWAY, True


@dataclass
class _Cell:
    requests: int = 0
    server_errors: int = 0
    client_errors: int = 0
    durations_ms: list[float] = field(default_factory=list)

    def add(self, status: int, duration_ms: float) -> None:
        self.requests += 1
        if status >= 500:
            self.server_errors += 1
        elif status >= 400:
            self.client_errors += 1
        if len(self.durations_ms) < MAX_SAMPLES_PER_BUCKET:
            self.durations_ms.append(duration_ms)


def percentile(sorted_values: list[float], q: float) -> float | None:
    """Nearest-rank percentile of an already-sorted list."""
    if not sorted_values:
        return None
    rank = max(1, math.ceil(q * len(sorted_values)))
    return round(sorted_values[rank - 1], 2)


class MetricsWindow(BaseModel):
    requests: int
    rps: float
    server_errors: int = Field(description="5xx responses")
    client_errors: int = Field(description="4xx responses")
    error_rate: float = Field(description="Server errors / requests (0..1)")
    p50_ms: float | None
    p95_ms: float | None
    p99_ms: float | None


class ServiceMetrics(MetricsWindow):
    service: str
    internal: bool = Field(description="Gateway-local traffic, excluded from totals")


class MetricsPoint(BaseModel):
    t: datetime
    requests: int
    rps: float
    server_errors: int
    client_errors: int
    p95_ms: float | None


class GatewayMetrics(BaseModel):
    scope: str = "this gateway process"
    collecting_since: datetime
    window_seconds: int
    bucket_seconds: int
    totals: MetricsWindow
    series: list[MetricsPoint]
    services: list[ServiceMetrics]


def _window(cells: list[_Cell], seconds: float) -> MetricsWindow:
    requests = sum(cell.requests for cell in cells)
    server_errors = sum(cell.server_errors for cell in cells)
    durations = sorted(d for cell in cells for d in cell.durations_ms)
    return MetricsWindow(
        requests=requests,
        rps=round(requests / seconds, 3) if seconds else 0.0,
        server_errors=server_errors,
        client_errors=sum(cell.client_errors for cell in cells),
        error_rate=round(server_errors / requests, 4) if requests else 0.0,
        p50_ms=percentile(durations, 0.50),
        p95_ms=percentile(durations, 0.95),
        p99_ms=percentile(durations, 0.99),
    )


class RequestMetrics:
    def __init__(self, *, clock=time.time) -> None:  # type: ignore[no-untyped-def]
        self._clock = clock
        self.started_at = clock()
        # bucket start (epoch seconds) -> group -> cell
        self._buckets: dict[int, dict[str, _Cell]] = {}
        self._internal: dict[str, bool] = {}

    def record(self, path: str, status: int, duration_ms: float) -> None:
        now = self._clock()
        group, internal = route_group(path)
        self._internal[group] = internal
        start = int(now // BUCKET_SECONDS) * BUCKET_SECONDS
        bucket = self._buckets.get(start)
        if bucket is None:
            bucket = self._buckets[start] = defaultdict(_Cell)
            horizon = start - RETENTION_SECONDS
            for old in [key for key in self._buckets if key < horizon]:
                del self._buckets[old]
        bucket[group].add(status, duration_ms)

    def snapshot(self, window_seconds: int) -> GatewayMetrics:
        now = self._clock()
        current = int(now // BUCKET_SECONDS) * BUCKET_SECONDS
        count = max(1, window_seconds // BUCKET_SECONDS)
        starts = [current - BUCKET_SECONDS * i for i in range(count - 1, -1, -1)]
        # The current bucket is still filling: rates use the time actually elapsed.
        elapsed = min(window_seconds, now - starts[0], now - self.started_at)
        elapsed = max(elapsed, 1.0)

        external_cells: list[_Cell] = []
        by_group: dict[str, list[_Cell]] = defaultdict(list)
        series: list[MetricsPoint] = []
        for start in starts:
            bucket = self._buckets.get(start, {})
            point_cells = []
            for group, cell in bucket.items():
                by_group[group].append(cell)
                if not self._internal.get(group, False):
                    external_cells.append(cell)
                    point_cells.append(cell)
            span = min(BUCKET_SECONDS, max(now - start, 1.0))
            point = _window(point_cells, span)
            series.append(
                MetricsPoint(
                    t=datetime.fromtimestamp(start, UTC),
                    requests=point.requests,
                    rps=point.rps,
                    server_errors=point.server_errors,
                    client_errors=point.client_errors,
                    p95_ms=point.p95_ms,
                )
            )

        services = [
            ServiceMetrics(
                service=group,
                internal=self._internal.get(group, False),
                **_window(cells, elapsed).model_dump(),
            )
            for group, cells in sorted(by_group.items())
        ]
        return GatewayMetrics(
            collecting_since=datetime.fromtimestamp(self.started_at, UTC),
            window_seconds=count * BUCKET_SECONDS,
            bucket_seconds=BUCKET_SECONDS,
            totals=_window(external_cells, elapsed),
            series=series,
            services=services,
        )


class MetricsMiddleware:
    """Pure ASGI, so it times the whole response (to its last byte) and skips WebSockets."""

    def __init__(self, app: ASGIApp, metrics: RequestMetrics) -> None:
        self.app = app
        self.metrics = metrics

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = time.perf_counter()
        status = 500  # if the app raises before responding, the client sees a 500

        async def timed_send(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, timed_send)
        finally:
            self.metrics.record(scope["path"], status, (time.perf_counter() - started) * 1000)


router = APIRouter(prefix="/v1/system", tags=["system"])


@router.get("/metrics", response_model=GatewayMetrics)
async def gateway_metrics(
    runtime: ServiceRuntime = Depends(get_runtime),
    window_seconds: int = Query(300, ge=BUCKET_SECONDS, le=RETENTION_SECONDS),
) -> GatewayMetrics:
    metrics: RequestMetrics = runtime.resources["metrics"]
    return metrics.snapshot(window_seconds)
