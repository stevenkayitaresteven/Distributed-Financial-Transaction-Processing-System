"""Reads and writes the ``auth`` schema. Used by the gateway and by ``make owner``."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncEngine

from services.api_gateway.app.auth.models import api_tokens, audit_log, owner, sessions
from shared.utilities.audit_chain import PgAuditLog

# After this many wrong attempts in a row, sign-in pauses: 1 minute, then
# doubling with each further failure, up to an hour.
FREE_ATTEMPTS = 5
MAX_LOCK = timedelta(hours=1)


def lock_duration(failed_logins: int) -> timedelta | None:
    if failed_logins < FREE_ATTEMPTS:
        return None
    # The exponent is capped: 2**6 minutes is past the hour already, and an endless
    # run of failures must not overflow timedelta (a 500 instead of a pause).
    return min(timedelta(minutes=2 ** min(failed_logins - FREE_ATTEMPTS, 6)), MAX_LOCK)


@dataclass(frozen=True)
class OwnerRecord:
    password_hash: str
    totp_secret: str
    totp_last_step: int
    failed_logins: int
    locked_until: datetime | None
    created_at: datetime
    last_login_at: datetime | None


@dataclass(frozen=True)
class SessionRecord:
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime


@dataclass(frozen=True)
class TokenRecord:
    label: str
    created_at: datetime
    last_used_at: datetime | None


class AuthStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine
        # The owner's sign-in history: append-only, hash-chained, kept by a reset.
        self.audit = PgAuditLog(engine, audit_log)

    # ------------------------------------------------------------------ owner
    async def owner(self) -> OwnerRecord | None:
        async with self.engine.connect() as conn:
            row = (
                await conn.execute(
                    select(
                        owner.c.password_hash,
                        owner.c.totp_secret,
                        owner.c.totp_last_step,
                        owner.c.failed_logins,
                        owner.c.locked_until,
                        owner.c.created_at,
                        owner.c.last_login_at,
                    )
                )
            ).one_or_none()
        return OwnerRecord(**row._mapping) if row is not None else None

    async def create_owner(self, *, password_hash: str, totp_secret: str) -> bool:
        """False if there is already an owner: there is only ever one."""
        async with self.engine.begin() as conn:
            result = await conn.execute(
                pg_insert(owner)
                .values(id=1, password_hash=password_hash, totp_secret=totp_secret)
                .on_conflict_do_nothing(index_elements=[owner.c.id])
            )
        return result.rowcount == 1

    async def delete_owner(self) -> None:
        """Remove the owner and everything that signs in as them (not the audit log)."""
        async with self.engine.begin() as conn:
            await conn.execute(delete(sessions))
            await conn.execute(delete(api_tokens))
            await conn.execute(delete(owner))

    async def set_password(self, *, password_hash: str, now: datetime) -> None:
        """A new password: lifts any sign-in pause and signs out every session."""
        async with self.engine.begin() as conn:
            await conn.execute(
                update(owner).values(
                    password_hash=password_hash,
                    password_changed_at=now,
                    failed_logins=0,
                    locked_until=None,
                )
            )
            await conn.execute(delete(sessions))

    async def record_failure(self, now: datetime) -> datetime | None:
        """Count a failed sign-in; returns until when sign-in is now paused, if it is."""
        async with self.engine.begin() as conn:
            failures = (
                await conn.execute(
                    update(owner)
                    .values(failed_logins=owner.c.failed_logins + 1)
                    .returning(owner.c.failed_logins)
                )
            ).scalar_one_or_none()
            if failures is None:
                return None
            pause = lock_duration(failures)
            if pause is None:
                return None
            locked_until = now + pause
            await conn.execute(update(owner).values(locked_until=locked_until))
        return locked_until

    async def record_success(
        self, *, step: int, now: datetime, new_password_hash: str | None = None
    ) -> bool:
        """Consume the code's time step. False if a sign-in already used this step
        (or a later one) in the meantime: the code is spent."""
        values: dict[str, object] = {
            "totp_last_step": step,
            "failed_logins": 0,
            "locked_until": None,
            "last_login_at": now,
        }
        if new_password_hash is not None:
            values["password_hash"] = new_password_hash
        async with self.engine.begin() as conn:
            result = await conn.execute(
                update(owner).where(owner.c.totp_last_step < step).values(**values)
            )
        return result.rowcount == 1

    # --------------------------------------------------------------- sessions
    async def create_session(
        self,
        *,
        token_hash: bytes,
        now: datetime,
        expires_at: datetime,
        client_ip: str | None,
        user_agent: str | None,
    ) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(delete(sessions).where(sessions.c.expires_at <= now))
            await conn.execute(
                insert(sessions).values(
                    token_hash=token_hash,
                    created_at=now,
                    last_seen_at=now,
                    expires_at=expires_at,
                    client_ip=(client_ip or "")[:64] or None,
                    user_agent=(user_agent or "")[:300] or None,
                )
            )

    async def session(self, token_hash: bytes) -> SessionRecord | None:
        async with self.engine.connect() as conn:
            row = (
                await conn.execute(
                    select(
                        sessions.c.created_at, sessions.c.last_seen_at, sessions.c.expires_at
                    ).where(sessions.c.token_hash == token_hash)
                )
            ).one_or_none()
        return SessionRecord(**row._mapping) if row is not None else None

    async def touch_session(self, token_hash: bytes, now: datetime) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(
                update(sessions).where(sessions.c.token_hash == token_hash).values(last_seen_at=now)
            )

    async def delete_session(self, token_hash: bytes) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(delete(sessions).where(sessions.c.token_hash == token_hash))

    async def count_sessions(self, now: datetime) -> int:
        async with self.engine.connect() as conn:
            return (
                await conn.execute(
                    select(func.count()).select_from(sessions).where(sessions.c.expires_at > now)
                )
            ).scalar_one()

    async def delete_sessions(self) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(delete(sessions))

    # ------------------------------------------------------------- API tokens
    async def replace_tokens(self, *, token_hash: bytes, label: str) -> None:
        """The owner has one API token: a new one revokes the old."""
        async with self.engine.begin() as conn:
            await conn.execute(delete(api_tokens))
            await conn.execute(insert(api_tokens).values(token_hash=token_hash, label=label))

    async def token(self, token_hash: bytes) -> TokenRecord | None:
        async with self.engine.connect() as conn:
            row = (
                await conn.execute(
                    select(
                        api_tokens.c.label, api_tokens.c.created_at, api_tokens.c.last_used_at
                    ).where(api_tokens.c.token_hash == token_hash)
                )
            ).one_or_none()
        return TokenRecord(**row._mapping) if row is not None else None

    async def tokens(self) -> list[TokenRecord]:
        async with self.engine.connect() as conn:
            rows = (
                await conn.execute(
                    select(api_tokens.c.label, api_tokens.c.created_at, api_tokens.c.last_used_at)
                )
            ).all()
        return [TokenRecord(**row._mapping) for row in rows]

    async def touch_token(self, token_hash: bytes, now: datetime) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(
                update(api_tokens)
                .where(api_tokens.c.token_hash == token_hash)
                .values(last_used_at=now)
            )
