"""Typed service configuration loaded from environment variables.

Every service reads the same core settings (database, Redis, logging) so that
operational behaviour is uniform across the fleet. Values come from environment
variables, which Docker Compose (or Kubernetes, later) injects per container.
"""

from __future__ import annotations

import os
from typing import Any, TypeVar

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class ServiceSettings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", case_sensitive=False)

    # Identity
    service_name: str = "unnamed-service"
    service_version: str = "0.1.0"
    environment: str = "development"
    log_level: str = "INFO"

    # PostgreSQL. Every service owns exactly one schema in the shared cluster;
    # its connections get that schema as search_path so it cannot touch
    # another service's tables by accident.
    database_url: str | None = None  # e.g. postgresql+asyncpg://user:pass@postgres:5432/fintech
    db_schema: str | None = None
    db_pool_size: int = Field(default=5, ge=1)
    db_max_overflow: int = Field(default=5, ge=0)
    db_pool_timeout_seconds: float = Field(default=5.0, gt=0)
    # Hard ceiling for any single SQL statement. A financial API must fail fast
    # rather than hold row locks while a slow query runs.
    db_statement_timeout_ms: int = Field(default=5000, ge=0)

    # Redis: health checks and the Redis Streams event bus.
    redis_url: str | None = None  # e.g. redis://redis:6379/0
    event_stream_maxlen: int = Field(default=100_000, ge=1000)

    # Health checks
    health_check_timeout_seconds: float = Field(default=2.0, gt=0)

    # Development-only diagnostics endpoints (event bus round-trip test).
    diagnostics_enabled: bool = False


# TypeVar rather than PEP 695 `def f[T: ...]` syntax keeps local tooling on Python 3.11.
SettingsT = TypeVar("SettingsT", bound=ServiceSettings)


def load_settings(
    cls: type[SettingsT] = ServiceSettings,  # type: ignore[assignment]
    **defaults: Any,
) -> SettingsT:
    """Build settings where environment variables override per-service defaults.

    pydantic-settings gives constructor arguments priority over the environment.
    Services want the opposite for their defaults (``service_name``,
    ``db_schema``...): code supplies a sensible default, and deployment
    configuration can still override it. So drop any default that the
    environment already sets.
    """
    env_keys = {key.upper() for key in os.environ}
    overridable = {key: value for key, value in defaults.items() if key.upper() not in env_keys}
    return cls(**overridable)
