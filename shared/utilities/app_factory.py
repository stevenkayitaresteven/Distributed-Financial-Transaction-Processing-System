"""One factory that turns a service's routers and event handlers into a FastAPI app.

Every service gets the same production behaviour from here:

* JSON logs carrying a request ID, which is propagated through ``X-Request-ID``;
* a PostgreSQL pool and a Redis client, opened at start-up and closed on shutdown;
* Redis Streams consumers running as background tasks;
* optionally a transactional-outbox relay publishing the service's events;
* ``/health/live`` and ``/health/ready``, with readiness covering every dependency;
* uniform JSON errors: 503 + Retry-After when a dependency is down, 500 for bugs.
"""

from __future__ import annotations

import logging
import re
import socket
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from functools import partial
from typing import Any

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse
from redis.asyncio import Redis
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError
from sqlalchemy import Table
from sqlalchemy import exc as sa_exc

from shared.events.bus import EventPublisher, StreamConsumer
from shared.events.envelope import EventEnvelope
from shared.events.outbox import OutboxRelay
from shared.utilities.config import ServiceSettings
from shared.utilities.database import Database
from shared.utilities.health import HealthCheck, build_health_router
from shared.utilities.logging_config import configure_logging, request_id_ctx
from shared.utilities.redis_client import create_redis, redis_ping

logger = logging.getLogger(__name__)

REQUEST_ID_HEADER = "X-Request-ID"
_VALID_REQUEST_ID = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
RETRY_AFTER_SECONDS = 5


class DependencyUnavailableError(RuntimeError):
    """Another service this one calls synchronously is unreachable or failing (HTTP 503)."""


# Errors meaning "a dependency is unreachable right now", not "this code is wrong".
_OUTAGE_ERRORS: tuple[type[BaseException], ...] = (
    OSError,  # connection refused, DNS failure, socket timeout
    sa_exc.OperationalError,  # Postgres down, restarting, or statement timeout
    sa_exc.InterfaceError,
    sa_exc.TimeoutError,  # connection pool exhausted
    RedisConnectionError,
    RedisTimeoutError,
    DependencyUnavailableError,
)


def is_dependency_outage(exc: BaseException) -> bool:
    if isinstance(exc, _OUTAGE_ERRORS):
        return True
    return isinstance(exc, sa_exc.DBAPIError) and exc.connection_invalidated


@dataclass
class ServiceRuntime:
    """Process-wide resources, created in the lifespan and stored on ``app.state.runtime``."""

    settings: ServiceSettings
    started_at: float
    db: Database | None = None
    redis: Redis | None = None
    publisher: EventPublisher | None = None
    consumers: list[StreamConsumer] = field(default_factory=list)
    outbox_relay: OutboxRelay | None = None
    # Service-specific resources, e.g. the gateway's upstream HTTP client.
    resources: dict[str, Any] = field(default_factory=dict)

    def require_db(self) -> Database:
        if self.db is None:
            raise RuntimeError(f"{self.settings.service_name}: DATABASE_URL is not configured")
        return self.db

    def notify_outbox(self) -> None:
        """Wake the outbox relay after a COMMIT that queued events (lower latency)."""
        if self.outbox_relay is not None:
            self.outbox_relay.notify()

    def require_redis(self) -> Redis:
        if self.redis is None:
            raise RuntimeError(f"{self.settings.service_name}: REDIS_URL is not configured")
        return self.redis

    def require_publisher(self) -> EventPublisher:
        if self.publisher is None:
            raise RuntimeError(f"{self.settings.service_name}: REDIS_URL is not configured")
        return self.publisher


ConsumerHandler = Callable[[EventEnvelope, ServiceRuntime], Awaitable[None]]
RuntimeHook = Callable[[ServiceRuntime], Awaitable[None]]
CheckFactory = Callable[[ServiceRuntime], HealthCheck]


@dataclass(frozen=True)
class ConsumerSpec:
    stream: str
    handler: ConsumerHandler
    group: str | None = None  # defaults to the service name: one group per service


def get_runtime(request: Request) -> ServiceRuntime:
    return request.app.state.runtime


def collect_checks(
    runtime: ServiceRuntime, extra_checks: Mapping[str, CheckFactory]
) -> dict[str, HealthCheck]:
    checks: dict[str, HealthCheck] = {}
    if runtime.db is not None:
        checks["postgres"] = runtime.db.ping
    if runtime.redis is not None:
        checks["redis"] = partial(redis_ping, runtime.redis)
    for consumer in runtime.consumers:
        checks[f"consumer:{consumer.stream}"] = consumer.health
    if runtime.outbox_relay is not None:
        checks["outbox"] = runtime.outbox_relay.health
    for name, factory in extra_checks.items():
        checks[name] = factory(runtime)
    return checks


def create_service_app(
    settings: ServiceSettings,
    *,
    title: str,
    description: str = "",
    routers: Sequence[APIRouter] = (),
    consumers: Sequence[ConsumerSpec] = (),
    outbox: Table | None = None,
    extra_checks: Mapping[str, CheckFactory] | None = None,
    on_startup: RuntimeHook | None = None,
    on_shutdown: RuntimeHook | None = None,
) -> FastAPI:
    configure_logging(settings.service_name, settings.log_level)
    extra_checks = dict(extra_checks or {})
    started_at = time.monotonic()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        runtime = ServiceRuntime(settings=settings, started_at=started_at)
        app.state.runtime = runtime

        # Connections are opened lazily: a service whose database is down still
        # starts and reports itself not-ready, rather than crash-looping.
        if settings.database_url:
            runtime.db = Database.from_settings(settings)
        if settings.redis_url:
            runtime.redis = create_redis(settings.redis_url)
            runtime.publisher = EventPublisher(runtime.redis, maxlen=settings.event_stream_maxlen)

        consumer_name = f"{settings.service_name}@{socket.gethostname()}"
        if consumers and runtime.redis is None:
            # Only sensible in unit tests: in Compose, REDIS_URL is always set.
            logger.warning(
                "REDIS_URL is not configured: event consumers are disabled",
                extra={"streams": [spec.stream for spec in consumers]},
            )
        for spec in consumers if runtime.redis is not None else ():
            consumer = StreamConsumer(
                runtime.redis,
                stream=spec.stream,
                group=spec.group or settings.service_name,
                consumer=consumer_name,
                handler=partial(spec.handler, runtime=runtime),
            )
            runtime.consumers.append(consumer)
            consumer.start()

        # The relay needs both ends: rows come from Postgres, events go to Redis.
        if outbox is not None and runtime.db is not None and runtime.redis is not None:
            runtime.outbox_relay = OutboxRelay(
                runtime.db, runtime.redis, outbox, maxlen=settings.event_stream_maxlen
            )
            runtime.outbox_relay.start()

        if on_startup is not None:
            await on_startup(runtime)
        logger.info(
            "service started",
            extra={"version": settings.service_version, "environment": settings.environment},
        )
        try:
            yield
        finally:
            for consumer in runtime.consumers:
                await consumer.stop()
            if runtime.outbox_relay is not None:
                await runtime.outbox_relay.stop()
            if on_shutdown is not None:
                await on_shutdown(runtime)
            if runtime.redis is not None:
                await runtime.redis.aclose()
            if runtime.db is not None:
                await runtime.db.dispose()
            logger.info("service stopped")

    app = FastAPI(
        title=title,
        description=description,
        version=settings.service_version,
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def request_context(request: Request, call_next):  # type: ignore[no-untyped-def]
        incoming = request.headers.get(REQUEST_ID_HEADER, "")
        # Reject arbitrary client input in our logs; mint a fresh ID instead.
        request_id = incoming if _VALID_REQUEST_ID.match(incoming) else uuid.uuid4().hex
        token = request_id_ctx.set(request_id)
        try:
            response = await call_next(request)
        except Exception as exc:
            # Log with the request ID still bound, and never leak internals to clients.
            # Error bodies use the same `detail` shape as FastAPI's HTTPException / 422.
            if is_dependency_outage(exc):
                # Transient: the caller may retry. Not a bug, so no 500.
                logger.warning(
                    "dependency unavailable",
                    extra={"path": request.url.path, "error": f"{type(exc).__name__}: {exc}"},
                )
                response = JSONResponse(
                    status_code=503,
                    content={"detail": "Service temporarily unavailable", "request_id": request_id},
                    headers={"Retry-After": str(RETRY_AFTER_SECONDS)},
                )
            else:
                logger.exception("unhandled error", extra={"path": request.url.path})
                response = JSONResponse(
                    status_code=500,
                    content={"detail": "Internal server error", "request_id": request_id},
                )
        finally:
            request_id_ctx.reset(token)
        response.headers[REQUEST_ID_HEADER] = request_id
        return response

    app.include_router(
        build_health_router(
            service=settings.service_name,
            version=settings.service_version,
            environment=settings.environment,
            started_at=started_at,
            checks_provider=lambda: collect_checks(app.state.runtime, extra_checks),
            timeout_s=settings.health_check_timeout_seconds,
        )
    )

    @app.get("/", include_in_schema=False)
    async def root() -> dict[str, str]:
        return {
            "service": settings.service_name,
            "version": settings.service_version,
            "docs": "/docs",
            "health": "/health/ready",
        }

    for router in routers:
        app.include_router(router)

    return app
