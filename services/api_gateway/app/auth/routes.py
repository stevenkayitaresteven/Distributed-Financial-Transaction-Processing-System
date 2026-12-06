"""``/v1/auth``: sign in, sign out, and whether the owner is signed in;
``/v1/audit``: the owner's sign-in history (owner only, like every route but these three).

There is no endpoint that creates the owner: only ``make owner`` on the
owner's own machine does, so no web page can ever claim the account first.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from services.api_gateway.app.auth.guard import bearer_token, session_cookie
from services.api_gateway.app.auth.service import (
    SESSION_COOKIE,
    SESSION_MAX,
    Authenticator,
    LoginOutcome,
    Way,
)
from shared.utilities.audit_chain import report

router = APIRouter(prefix="/v1/auth", tags=["auth"])
audit_router = APIRouter(prefix="/v1/audit", tags=["auth"])

NO_OWNER = "There is no owner account yet. On this computer, in the DFTPS folder, run: make owner"


class LoginRequest(BaseModel):
    password: str = Field(min_length=1, max_length=1024)
    code: str = Field(
        min_length=1, max_length=16, description="6 digits from the authenticator app"
    )


class SessionStatus(BaseModel):
    owner_exists: bool
    authenticated: bool
    via: Way | None = None
    expires_at: datetime | None = None


def authenticator(request: Request) -> Authenticator | None:
    return request.app.state.runtime.resources.get("auth")


def _unavailable() -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": "Sign-in is not available yet."})


def _client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client is not None else None


@router.get("/session", response_model=SessionStatus)
async def session_status(request: Request) -> SessionStatus | JSONResponse:
    """Always 200, so a signed-out dashboard can decide what to show without an error."""
    auth = authenticator(request)
    if auth is None:
        return _unavailable()
    if not await auth.owner_exists():
        return SessionStatus(owner_exists=False, authenticated=False)
    way = await auth.identify(
        bearer=bearer_token(request.headers), cookie=session_cookie(request.headers)
    )
    return SessionStatus(owner_exists=True, authenticated=way is not None, via=way)


@router.post("/login", response_model=SessionStatus)
async def login(body: LoginRequest, request: Request) -> SessionStatus | JSONResponse:
    auth = authenticator(request)
    if auth is None:
        return _unavailable()
    result = await auth.login(
        password=body.password,
        code=body.code,
        client_ip=_client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    if result.outcome is LoginOutcome.NO_OWNER:
        return JSONResponse(status_code=409, content={"detail": NO_OWNER})
    if result.outcome is LoginOutcome.LOCKED:
        seconds = result.retry_after_seconds or 60
        minutes = max(1, round(seconds / 60))
        return JSONResponse(
            status_code=429,
            content={
                "detail": f"Too many wrong attempts. Try again in {minutes} minute"
                + ("s." if minutes != 1 else ".")
            },
            headers={"Retry-After": str(seconds)},
        )
    if result.outcome is LoginOutcome.WRONG:
        return JSONResponse(status_code=401, content={"detail": "Wrong password or code."})

    assert result.session_token is not None and result.expires_at is not None
    response = JSONResponse(
        content=SessionStatus(
            owner_exists=True, authenticated=True, via=Way.SESSION, expires_at=result.expires_at
        ).model_dump(mode="json")
    )
    response.set_cookie(
        SESSION_COOKIE,
        result.session_token,
        max_age=int(SESSION_MAX.total_seconds()),
        path="/",
        httponly=True,
        samesite="strict",
        secure=request.headers.get("x-forwarded-proto", request.url.scheme) == "https",
    )
    return response


@router.post("/logout", status_code=204)
async def logout(request: Request) -> Response:
    auth = authenticator(request)
    token = session_cookie(request.headers)
    if auth is not None and token is not None:
        await auth.logout(token)
    response = Response(status_code=204)
    response.delete_cookie(SESSION_COOKIE, path="/", httponly=True, samesite="strict")
    return response


@audit_router.get("", response_model=None)
async def owner_audit(
    request: Request, limit: int = Query(default=50, ge=1, le=1000)
) -> dict[str, Any] | JSONResponse:
    """The owner's audit log: whether its hash chain is intact, and its newest entries."""
    auth = authenticator(request)
    if auth is None:
        return _unavailable()
    return await report(auth.store.audit, limit)
