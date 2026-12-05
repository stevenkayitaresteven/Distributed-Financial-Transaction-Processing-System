"""Reverse proxy: ``/v1/<resource>/...`` is forwarded to the service that owns <resource>.

Clients only ever talk to the gateway. JWT authentication, rate limiting and
request signing are added here in later phases, in one place, rather than in
every service.
"""

from __future__ import annotations

import logging
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse

from services.api_gateway.app.config import GatewaySettings
from shared.utilities.app_factory import ServiceRuntime, get_runtime
from shared.utilities.logging_config import request_id_ctx

logger = logging.getLogger(__name__)

# First path segment after /v1/  ->  owning service.
ROUTE_TABLE: dict[str, str] = {
    "accounts": "account-service",
    "transfers": "payment-service",
    "deposits": "payment-service",
    "payments": "payment-service",
    "diagnostics": "payment-service",
    "balances": "ledger-service",
    "ledger": "ledger-service",
    "notifications": "notification-service",
    "risk": "risk-service",
    "exchange": "exchange-service",
}

# Connection-level headers must not be forwarded by a proxy (RFC 9110 section 7.6.1).
# content-length / content-encoding are recomputed for the re-sent body.
_HOP_BY_HOP = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
        "host",
        "content-length",
        "content-encoding",
    }
)

router = APIRouter()


def _error(status_code: int, detail: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code, content={"detail": detail, "request_id": request_id_ctx.get()}
    )


@router.api_route(
    "/v1/{path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    include_in_schema=False,
)
async def proxy(path: str, request: Request, runtime: ServiceRuntime = Depends(get_runtime)):
    if ".." in path.split("/"):
        return _error(400, "invalid path")

    resource = path.split("/", 1)[0]
    service = ROUTE_TABLE.get(resource)
    if service is None:
        return _error(404, f"no route for /v1/{resource}")

    settings: GatewaySettings = runtime.settings  # type: ignore[assignment]
    client: httpx.AsyncClient = runtime.resources["http"]
    url = f"{settings.service_urls()[service]}/v1/{quote(path, safe='/-._~')}"
    if request.url.query:
        url = f"{url}?{request.url.query}"

    headers = {k: v for k, v in request.headers.items() if k.lower() not in _HOP_BY_HOP}
    headers["x-request-id"] = request_id_ctx.get() or ""
    if request.client is not None:
        headers["x-forwarded-for"] = request.client.host

    try:
        upstream = await client.request(
            request.method, url, content=await request.body(), headers=headers
        )
    except httpx.TimeoutException:
        logger.warning("upstream timeout", extra={"upstream": service, "path": path})
        return _error(504, f"{service} timed out")
    except httpx.TransportError as exc:
        logger.warning(
            "upstream unreachable", extra={"upstream": service, "path": path, "error": str(exc)}
        )
        return _error(502, f"{service} is unavailable")

    response_headers = {
        k: v
        for k, v in upstream.headers.items()
        if k.lower() not in _HOP_BY_HOP and k.lower() != "x-request-id"
    }
    response_headers["x-upstream-service"] = service
    return Response(
        content=upstream.content, status_code=upstream.status_code, headers=response_headers
    )
