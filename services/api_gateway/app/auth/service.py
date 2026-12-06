"""Signing in as the owner, and recognising them on every request afterwards.

Two ways in, both checked by the gateway before anything is proxied:

* **The dashboard**: password (Argon2id) plus a 6-digit code from an
  authenticator app (TOTP). Success gives a session cookie: HttpOnly (page
  scripts cannot read it), SameSite=Strict (other sites cannot send it), ended
  after 30 minutes without use and 12 hours at most.
* **Scripts on the owner's machine** (`make verify`, `make seed`...): the API
  token that `make owner` wrote to ``.dftps/api-token``, sent as
  ``Authorization: Bearer``.

Every sign-in, failed attempt and sign-out is written to the owner's audit
log (``auth.audit_log``), a hash chain that shows any later change.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from services.api_gateway.app.auth import passwords, totp
from services.api_gateway.app.auth.store import AuthStore

logger = logging.getLogger(__name__)

SESSION_COOKIE = "dftps_session"
SESSION_IDLE = timedelta(minutes=30)
SESSION_MAX = timedelta(hours=12)
TOKEN_PREFIX = "dftps_"
# How long a verified credential is remembered in this process, sparing the
# database a query per request. A sign-out here takes effect at once; one in
# another gateway process within this time.
CACHE_SECONDS = 5.0
TOUCH_EVERY = timedelta(minutes=1)


def new_secret_token(prefix: str = "") -> str:
    return prefix + secrets.token_urlsafe(32)  # 256 random bits


def token_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def digest_id(token: str) -> str:
    """A short name for a session or token in the audit log: its hash's start,
    which matches the stored hash and cannot be turned back into the token."""
    return token_hash(token).hex()[:12]


def _seen(client_ip: str | None, user_agent: str | None) -> dict[str, str | None]:
    return {
        "client_ip": (client_ip or "")[:64] or None,
        "user_agent": (user_agent or "")[:120] or None,
    }


class Way(StrEnum):
    SESSION = "session"
    TOKEN = "token"


class LoginOutcome(StrEnum):
    OK = "ok"
    WRONG = "wrong"  # password or code: never says which
    LOCKED = "locked"
    NO_OWNER = "no_owner"


@dataclass(frozen=True)
class LoginResult:
    outcome: LoginOutcome
    session_token: str | None = None
    expires_at: datetime | None = None
    retry_after_seconds: int | None = None


class Authenticator:
    def __init__(self, store: AuthStore, *, clock: Callable[[], float] = time.time) -> None:
        self.store = store
        self._clock = clock
        self._cache: dict[tuple[Way, bytes], float] = {}

    def _now(self) -> datetime:
        return datetime.fromtimestamp(self._clock(), UTC)

    async def owner_exists(self) -> bool:
        return await self.store.owner() is not None

    async def login(
        self, *, password: str, code: str, client_ip: str | None, user_agent: str | None
    ) -> LoginResult:
        record = await self.store.owner()
        if record is None:
            return LoginResult(LoginOutcome.NO_OWNER)
        seen = _seen(client_ip, user_agent)
        now = self._now()
        if record.locked_until is not None and record.locked_until > now:
            wait = math.ceil((record.locked_until - now).total_seconds())
            await self.store.audit.append("sign_in_refused", {"reason": "paused", **seen})
            return LoginResult(LoginOutcome.LOCKED, retry_after_seconds=wait)

        # Argon2id takes tens of milliseconds of CPU: keep the event loop free.
        password_ok = await asyncio.to_thread(
            passwords.verify_password, record.password_hash, password
        )
        step = totp.matching_step(
            record.totp_secret, code, now=self._clock(), after_step=record.totp_last_step
        )
        if not password_ok or step is None:
            locked_until = await self.store.record_failure(now)
            logger.warning("owner sign-in failed", extra={"client_ip": client_ip})
            # Which of the two was wrong is not written down either: only that it failed.
            failure: dict[str, object] = {"reason": "wrong_password_or_code", **seen}
            if locked_until is not None:
                wait = math.ceil((locked_until - now).total_seconds())
                await self.store.audit.append("sign_in_failed", {**failure, "paused_for_s": wait})
                return LoginResult(LoginOutcome.LOCKED, retry_after_seconds=wait)
            await self.store.audit.append("sign_in_failed", failure)
            return LoginResult(LoginOutcome.WRONG)

        rehashed = (
            await asyncio.to_thread(passwords.hash_password, password)
            if passwords.needs_rehash(record.password_hash)
            else None
        )
        if not await self.store.record_success(step=step, now=now, new_password_hash=rehashed):
            # Another sign-in used this code a moment ago.
            await self.store.record_failure(now)
            await self.store.audit.append("sign_in_failed", {"reason": "code_already_used", **seen})
            return LoginResult(LoginOutcome.WRONG)

        token = new_secret_token()
        expires_at = now + SESSION_MAX
        await self.store.create_session(
            token_hash=token_hash(token),
            now=now,
            expires_at=expires_at,
            client_ip=client_ip,
            user_agent=user_agent,
        )
        logger.info("owner signed in", extra={"client_ip": client_ip})
        await self.store.audit.append("signed_in", {**seen, "session": digest_id(token)})
        return LoginResult(LoginOutcome.OK, session_token=token, expires_at=expires_at)

    async def logout(self, session_token: str) -> None:
        digest = token_hash(session_token)
        self._cache.pop((Way.SESSION, digest), None)
        if await self.store.session(digest) is None:
            return  # an old or made-up cookie: nothing to end, nothing to record
        await self.store.delete_session(digest)
        await self.store.audit.append("signed_out", {"session": digest_id(session_token)})

    async def session_valid(self, session_token: str) -> bool:
        digest = token_hash(session_token)
        if self._cached(Way.SESSION, digest):
            return True
        record = await self.store.session(digest)
        if record is None:
            return False
        now = self._now()
        if now >= record.expires_at or now - record.last_seen_at >= SESSION_IDLE:
            await self.store.delete_session(digest)
            return False
        if now - record.last_seen_at >= TOUCH_EVERY:
            await self.store.touch_session(digest, now)
        self._remember(Way.SESSION, digest)
        return True

    async def api_token_valid(self, api_token: str) -> bool:
        if not api_token.startswith(TOKEN_PREFIX):
            return False
        digest = token_hash(api_token)
        if self._cached(Way.TOKEN, digest):
            return True
        record = await self.store.token(digest)
        if record is None:
            return False
        now = self._now()
        if record.last_used_at is None or now - record.last_used_at >= TOUCH_EVERY:
            await self.store.touch_token(digest, now)
        self._remember(Way.TOKEN, digest)
        return True

    async def identify(self, *, bearer: str | None, cookie: str | None) -> Way | None:
        """Who is calling: the owner through a token or a session, or nobody."""
        if bearer is not None:
            return Way.TOKEN if await self.api_token_valid(bearer) else None
        if cookie is not None:
            return Way.SESSION if await self.session_valid(cookie) else None
        return None

    def _cached(self, way: Way, digest: bytes) -> bool:
        until = self._cache.get((way, digest))
        return until is not None and until > time.monotonic()

    def _remember(self, way: Way, digest: bytes) -> None:
        if len(self._cache) > 1000:
            self._cache.clear()
        self._cache[(way, digest)] = time.monotonic() + CACHE_SECONDS
