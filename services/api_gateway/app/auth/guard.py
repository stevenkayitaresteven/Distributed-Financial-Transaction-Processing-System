"""The owner-only gate in front of every gateway route, HTTP and WebSocket alike.

In order, for each request:

1. **Host**: only names this machine answers to (``localhost``...). A web page
   that points its own domain at 127.0.0.1 (DNS rebinding) is refused.
2. **Origin**: a browser request that changes something (POST, PATCH...) or
   opens the live WebSocket must come from the same origin it is sent to. A page
   on another site, or on another port of this machine, cannot make the
   owner's browser act on its behalf with the owner's cookie (CSRF).
3. **Owner**: everything except health probes and the sign-in endpoints needs
   the owner's session cookie or API token. Otherwise: 401.
4. **Still the owner**: a live WebSocket outlasts the request that opened it,
   so before it sends anything the credential is checked again, once a minute;
   when it no longer holds (signed out, expired), the socket is closed.

Pure ASGI, so it covers the WebSocket handshake that ``BaseHTTPMiddleware`` skips.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable, Iterable
from http.cookies import SimpleCookie
from urllib.parse import urlsplit

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from starlette.websockets import WebSocketDisconnect

from services.api_gateway.app.auth.service import SESSION_COOKIE, Authenticator

logger = logging.getLogger(__name__)

PUBLIC_PATHS = frozenset(
    {
        "/health/live",  # Docker's health check
        "/health/ready",
        "/v1/auth/session",  # tells the dashboard whether to show the sign-in form
        "/v1/auth/login",
        "/v1/auth/logout",
    }
)
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
# Close code for a refused WebSocket handshake: "policy violation" (RFC 6455).
WS_POLICY_VIOLATION = 1008
# How often an open WebSocket checks that its owner is still signed in.
RECHECK_SECONDS = 60.0


def hostname(host_header: str) -> str:
    """``localhost:3000`` -> ``localhost``; ``[::1]:8000`` -> ``::1``."""
    host = host_header.strip().lower()
    if host.startswith("["):
        return host[1 : host.find("]")] if "]" in host else host
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def bearer_token(headers: Headers) -> str | None:
    value = headers.get("authorization", "")
    scheme, _, token = value.partition(" ")
    if scheme.lower() == "bearer" and token.strip():
        return token.strip()
    return None


def session_cookie(headers: Headers) -> str | None:
    raw = headers.get("cookie")
    if not raw:
        return None
    cookies = SimpleCookie()
    try:
        cookies.load(raw)
    except Exception:  # a malformed Cookie header is just "no cookie"
        return None
    morsel = cookies.get(SESSION_COOKIE)
    return morsel.value if morsel is not None and morsel.value else None


def same_origin(headers: Headers) -> bool:
    """Whether a browser says this request comes from the page's own origin.

    Browsers send ``Origin`` with every cross-origin request, with same-origin
    POSTs and with every WebSocket handshake. Clients that are not browsers
    (curl, the verify script) send neither header and cannot be tricked into
    using a cookie they never had.
    """
    origin = headers.get("origin")
    if origin is not None:
        host = headers.get("host", "").lower()
        return origin != "null" and urlsplit(origin).netloc.lower() == host
    fetch_site = headers.get("sec-fetch-site")
    return fetch_site is None or fetch_site in {"same-origin", "none"}


class OwnerGuard:
    def __init__(
        self,
        app: ASGIApp,
        *,
        allowed_hosts: Callable[[], Iterable[str]],
        authenticator: Callable[[Scope], Authenticator | None],
    ) -> None:
        self.app = app
        self.allowed_hosts = allowed_hosts
        self.authenticator = authenticator

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        websocket = scope["type"] == "websocket"
        allowed = {name.lower() for name in self.allowed_hosts()}
        if hostname(headers.get("host", "")) not in allowed:
            await self._refuse(scope, receive, send, 400, "Unknown host.")
            return

        bearer = bearer_token(headers)
        changes_state = websocket or scope.get("method", "GET") not in SAFE_METHODS
        if bearer is None and changes_state and not same_origin(headers):
            logger.warning(
                "cross-origin request refused",
                extra={"path": scope["path"], "origin": headers.get("origin")},
            )
            await self._refuse(scope, receive, send, 403, "Cross-origin request refused.")
            return

        if scope["path"] in PUBLIC_PATHS:
            await self.app(scope, receive, send)
            return

        authenticator = self.authenticator(scope)
        if authenticator is None:
            await self._refuse(scope, receive, send, 503, "Sign-in is not available yet.")
            return
        cookie = session_cookie(headers)
        try:
            way = await authenticator.identify(bearer=bearer, cookie=cookie)
        except Exception:  # e.g. the database is down: refuse, never wave through
            logger.exception("could not check the owner's credentials")
            await self._refuse(scope, receive, send, 503, "Sign-in is not available right now.")
            return
        if way is None:
            await self._refuse(scope, receive, send, 401, "Sign in to DFTPS first.")
            return
        if websocket:
            send = _rechecking(send, authenticator, bearer=bearer, cookie=cookie)
        await self.app(scope, receive, send)

    @staticmethod
    async def _refuse(scope: Scope, receive: Receive, send: Send, status: int, detail: str) -> None:
        if scope["type"] == "websocket":
            # Closing before accepting makes the server answer the handshake with 403.
            await receive()  # websocket.connect
            await send({"type": "websocket.close", "code": WS_POLICY_VIOLATION, "reason": detail})
            return
        body = json.dumps({"detail": detail}).encode()
        headers = [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode()),
            (b"cache-control", b"no-store"),
        ]
        if status == 401:
            headers.append((b"www-authenticate", b'Bearer realm="DFTPS"'))
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": body})


def _rechecking(
    send: Send, authenticator: Authenticator, *, bearer: str | None, cookie: str | None
) -> Send:
    """``send`` for a WebSocket that checks, before a message goes out and at most
    every RECHECK_SECONDS, that the credential which opened it is still valid."""
    checked_at = time.monotonic()
    closed = False

    async def checked_send(message: Message) -> None:
        nonlocal checked_at, closed
        if closed:
            return
        if message["type"] == "websocket.send" and time.monotonic() - checked_at >= RECHECK_SECONDS:
            checked_at = time.monotonic()
            try:
                valid = await authenticator.identify(bearer=bearer, cookie=cookie) is not None
            except Exception:
                logger.exception("could not recheck the owner's credentials")
                valid = False  # fail closed: the dashboard reconnects
            if not valid:
                closed = True
                code, reason = WS_POLICY_VIOLATION, "Signed out."
                await send({"type": "websocket.close", "code": code, "reason": reason})
                raise WebSocketDisconnect(code, reason)
        await send(message)

    return checked_send
