"""API Gateway: the single entry point for clients.

* Reverse proxy: ``/v1/<resource>/...`` to the service that owns it.
* Aggregated system health: ``/health/system``.
* Operations views for the dashboard: the event log and its live WebSocket feed,
  request metrics, event-bus stream stats and an hour of availability history.
* The owner's sign-in (``/v1/auth``): DFTPS is a private, single-user system, and
  every other route, WebSocket included, answers only its owner (``auth.guard``).
"""

import httpx
from starlette.types import Scope

from services.api_gateway.app import (
    availability,
    event_feed,
    metrics,
    proxy,
    stream_stats,
    system_health,
)
from services.api_gateway.app.auth import routes as auth_routes
from services.api_gateway.app.auth.guard import OwnerGuard
from services.api_gateway.app.auth.service import Authenticator
from services.api_gateway.app.auth.store import AuthStore
from services.api_gateway.app.config import GatewaySettings
from shared.events import streams
from shared.utilities.app_factory import ServiceRuntime, create_service_app
from shared.utilities.config import load_settings

settings = load_settings(GatewaySettings, service_name="api-gateway", db_schema="auth")
request_metrics = metrics.RequestMetrics()


async def on_startup(runtime: ServiceRuntime) -> None:
    runtime.resources["http"] = httpx.AsyncClient(
        timeout=httpx.Timeout(
            settings.upstream_timeout_seconds, connect=settings.upstream_connect_timeout_seconds
        ),
        limits=httpx.Limits(max_connections=200, max_keepalive_connections=50),
        follow_redirects=False,
        trust_env=False,  # internal traffic must never be routed through an HTTP proxy
    )
    runtime.resources["metrics"] = request_metrics
    if runtime.db is not None:
        runtime.resources["auth"] = Authenticator(AuthStore(runtime.db.engine))

    if runtime.redis is not None:
        broadcaster = event_feed.EventBroadcaster(runtime.redis, streams.BUSINESS)
        broadcaster.start()
        runtime.resources["broadcaster"] = broadcaster

    tracker = availability.AvailabilityTracker(runtime)
    tracker.start()
    runtime.resources["availability"] = tracker


async def on_shutdown(runtime: ServiceRuntime) -> None:
    await runtime.resources["availability"].stop()
    if "broadcaster" in runtime.resources:
        await runtime.resources["broadcaster"].stop()
    await runtime.resources["http"].aclose()


app = create_service_app(
    settings,
    title="API Gateway",
    description=(
        "Single entry point: routes /v1/* to services; aggregates system health; "
        "serves the operations dashboard's event log, live feed and metrics."
    ),
    # The proxy's /v1/{path} catch-all must come last.
    routers=[
        auth_routes.router,
        auth_routes.audit_router,
        system_health.router,
        event_feed.router,
        metrics.router,
        stream_stats.router,
        availability.router,
        proxy.router,
    ],
    on_startup=on_startup,
    on_shutdown=on_shutdown,
)


def _authenticator(scope: Scope) -> Authenticator | None:
    return scope["app"].state.runtime.resources.get("auth")


# Added first so that it runs inside the metrics middleware: refusals are counted too.
app.add_middleware(
    OwnerGuard, allowed_hosts=settings.allowed_host_names, authenticator=_authenticator
)
app.add_middleware(metrics.MetricsMiddleware, metrics=request_metrics)
