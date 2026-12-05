"""Health-check response contracts shared by every service and the gateway."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field


class HealthStatus(StrEnum):
    OK = "ok"  # every dependency reachable
    DEGRADED = "degraded"  # system view only: some services down, others up
    DOWN = "down"  # at least one required dependency unreachable


class DependencyHealth(BaseModel):
    status: Literal["ok", "fail"]
    latency_ms: float
    details: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None


class LivenessReport(BaseModel):
    """Answers only 'is the process alive?': never touches dependencies."""

    service: str
    status: Literal["ok"] = "ok"
    version: str
    uptime_seconds: float


class ServiceHealth(BaseModel):
    """Answers 'can this instance do useful work right now?'."""

    service: str
    version: str
    environment: str
    status: HealthStatus
    checked_at: datetime
    dependencies: dict[str, DependencyHealth]


class ServiceProbe(BaseModel):
    """The gateway's view of one downstream service."""

    url: str
    status: HealthStatus
    http_status: int | None = None
    latency_ms: float
    report: ServiceHealth | None = None
    error: str | None = None


class SystemHealth(BaseModel):
    status: HealthStatus
    checked_at: datetime
    gateway: ServiceHealth
    services: dict[str, ServiceProbe]
