"""The owner's sign-in without a database: an in-memory AuthStore, and a gateway
test client that is already signed in as the owner."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime

from fastapi.testclient import TestClient

from services.api_gateway.app.auth.service import Way
from services.api_gateway.app.auth.store import (
    OwnerRecord,
    SessionRecord,
    TokenRecord,
    lock_duration,
)
from services.api_gateway.app.main import app
from shared.utilities.audit_chain import MemoryAuditLog


class FakeAuthStore:
    """Behaves like AuthStore (services/api_gateway/app/auth/store.py), in memory."""

    def __init__(self) -> None:
        self.record: OwnerRecord | None = None
        self.sessions: dict[bytes, SessionRecord] = {}
        self.api_tokens: dict[bytes, TokenRecord] = {}
        self.audit = MemoryAuditLog()

    async def owner(self) -> OwnerRecord | None:
        return self.record

    async def create_owner(self, *, password_hash: str, totp_secret: str) -> bool:
        if self.record is not None:
            return False
        self.record = OwnerRecord(
            password_hash=password_hash,
            totp_secret=totp_secret,
            totp_last_step=0,
            failed_logins=0,
            locked_until=None,
            created_at=datetime.now(UTC),
            last_login_at=None,
        )
        return True

    async def delete_owner(self) -> None:
        self.record = None
        self.sessions.clear()
        self.api_tokens.clear()

    async def set_password(self, *, password_hash: str, now: datetime) -> None:
        assert self.record is not None
        self.record = replace(
            self.record, password_hash=password_hash, failed_logins=0, locked_until=None
        )
        self.sessions.clear()

    async def record_failure(self, now: datetime) -> datetime | None:
        if self.record is None:
            return None
        failures = self.record.failed_logins + 1
        pause = lock_duration(failures)
        locked_until = now + pause if pause is not None else None
        self.record = replace(
            self.record,
            failed_logins=failures,
            locked_until=locked_until if pause is not None else self.record.locked_until,
        )
        return locked_until

    async def record_success(
        self, *, step: int, now: datetime, new_password_hash: str | None = None
    ) -> bool:
        assert self.record is not None
        if self.record.totp_last_step >= step:
            return False
        self.record = replace(
            self.record,
            totp_last_step=step,
            failed_logins=0,
            locked_until=None,
            last_login_at=now,
            password_hash=new_password_hash or self.record.password_hash,
        )
        return True

    async def create_session(
        self,
        *,
        token_hash: bytes,
        now: datetime,
        expires_at: datetime,
        client_ip: str | None,
        user_agent: str | None,
    ) -> None:
        self.sessions[token_hash] = SessionRecord(
            created_at=now, last_seen_at=now, expires_at=expires_at
        )

    async def session(self, token_hash: bytes) -> SessionRecord | None:
        return self.sessions.get(token_hash)

    async def touch_session(self, token_hash: bytes, now: datetime) -> None:
        if token_hash in self.sessions:
            self.sessions[token_hash] = replace(self.sessions[token_hash], last_seen_at=now)

    async def delete_session(self, token_hash: bytes) -> None:
        self.sessions.pop(token_hash, None)

    async def count_sessions(self, now: datetime) -> int:
        return sum(1 for record in self.sessions.values() if record.expires_at > now)

    async def delete_sessions(self) -> None:
        self.sessions.clear()

    async def replace_tokens(self, *, token_hash: bytes, label: str) -> None:
        self.api_tokens = {
            token_hash: TokenRecord(label=label, created_at=datetime.now(UTC), last_used_at=None)
        }

    async def token(self, token_hash: bytes) -> TokenRecord | None:
        return self.api_tokens.get(token_hash)

    async def tokens(self) -> list[TokenRecord]:
        return list(self.api_tokens.values())

    async def touch_token(self, token_hash: bytes, now: datetime) -> None:
        if token_hash in self.api_tokens:
            self.api_tokens[token_hash] = replace(self.api_tokens[token_hash], last_used_at=now)


class AlwaysOwner:
    """An authenticator that takes every caller for the owner: for tests about
    something other than signing in."""

    async def owner_exists(self) -> bool:
        return True

    async def identify(self, *, bearer: str | None, cookie: str | None) -> Way | None:
        return Way.TOKEN

    async def logout(self, session_token: str) -> None:
        return None


@contextmanager
def owner_client() -> Iterator[TestClient]:
    """The gateway app, called from this computer (Host: localhost) by its owner."""
    with TestClient(app, base_url="http://localhost") as client:
        app.state.runtime.resources["auth"] = AlwaysOwner()
        yield client
