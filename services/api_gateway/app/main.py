"""API Gateway: the single entry point for clients.

Phase 1: reverse proxy to the services, plus aggregated system health.
Next:    JWT authentication, rate limiting (Redis) and request validation at the edge.
"""

import httpx

from services.api_gateway.app import proxy, system_health
from services.api_gateway.app.config import GatewaySettings
from shared.utilities.app_factory import ServiceRuntime, create_service_app
from shared.utilities.config import load_settings

settings = load_settings(GatewaySettings, service_name="api-gateway")


async def open_http_client(runtime: ServiceRuntime) -> None:
    runtime.resources["http"] = httpx.AsyncClient(
        timeout=httpx.Timeout(
            settings.upstream_timeout_seconds, connect=settings.upstream_connect_timeout_seconds
        ),
        limits=httpx.Limits(max_connections=200, max_keepalive_connections=50),
        follow_redirects=False,
        trust_env=False,  # internal traffic must never be routed through an HTTP proxy
    )


async def close_http_client(runtime: ServiceRuntime) -> None:
    await runtime.resources["http"].aclose()


app = create_service_app(
    settings,
    title="API Gateway",
    description="Single entry point: routes /v1/* to services; aggregates system health.",
    routers=[system_health.router, proxy.router],
    on_startup=open_http_client,
    on_shutdown=close_http_client,
)
