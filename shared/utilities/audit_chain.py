"""Tamper-evident audit logs: append-only hash chains.

The format is dftps-signer's key-use log (``signer/src/audit.rs``), so one
verifier checks all three of DFTPS's logs (the owner's sign-ins, the exchange
mirror, the signer's key use)::

    hash = SHA-256(prev || {"seq":N,"at":"...","event":"...","detail":{...}})

``prev`` is the previous entry's hash as 32 bytes (32 zero bytes for the
first entry); the JSON is compact, its keys in that order, the keys inside
``detail`` sorted. Changing, removing or reordering an entry breaks every hash
after it. That shows *that* the log was changed, and where. It does not stop
someone who can write the database from recomputing every hash after a change:
``make audit`` writes the heads down outside the database for that.

``detail`` holds strings, whole numbers, booleans, null, lists and objects:
no floats, whose JSON spelling differs between Python and Rust.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import BigInteger, Column, MetaData, String, Table, Text, select, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession

GENESIS = bytes(32)
GENESIS_HEX = GENESIS.hex()
MAX_TAIL = 1000


def now_at(clock: Callable[[], float] = time.time) -> str:
    """UTC, RFC 3339, milliseconds: ``2026-12-06T10:00:00.000Z``, like the signer."""
    moment = datetime.fromtimestamp(clock(), UTC)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def _check(value: Any, where: str = "detail") -> None:
    if value is None or isinstance(value, (str, bool, int)):
        return
    if isinstance(value, float):
        raise TypeError(f"{where} holds a float: write it as a string or a whole number")
    if isinstance(value, Mapping):
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError(f"{where} has a key that is not a string: {key!r}")
            _check(item, f"{where}.{key}")
        return
    if isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _check(item, f"{where}[{index}]")
        return
    raise TypeError(f"{where} holds a {type(value).__name__}")


def _json(value: Any, *, sort_keys: bool = False) -> str:
    # serde_json's spelling: compact, UTF-8 as is, the same escapes for quotes,
    # backslashes and control characters.
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=sort_keys)


def canonical_detail(detail: Mapping[str, Any]) -> str:
    _check(detail)
    return _json(dict(detail), sort_keys=True)


def entry_hash(prev: bytes, seq: int, at: str, event: str, detail_json: str) -> bytes:
    body = f'{{"seq":{seq},"at":{_json(at)},"event":{_json(event)},"detail":{detail_json}}}'
    return hashlib.sha256(prev + body.encode()).digest()


@dataclass(frozen=True)
class Entry:
    seq: int
    at: str
    event: str
    detail: str  # canonical JSON, exactly as hashed
    prev: str
    hash: str

    def as_dict(self) -> dict[str, Any]:
        return {**asdict(self), "detail": json.loads(self.detail)}


@dataclass(frozen=True)
class Verification:
    entries: int
    head: str  # the last entry's hash: write it down to detect a full rewrite later
    intact: bool
    first_bad_seq: int | None = None
    problem: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _hex32(value: Any) -> bytes | None:
    try:
        raw = bytes.fromhex(str(value))
    except ValueError:
        return None
    return raw if len(raw) == 32 else None


def verify(
    entries: Iterable[Mapping[str, Any] | Entry], *, after: tuple[int, bytes] | None = None
) -> Verification:
    """Check a whole chain, oldest first, as the signer's ``audit`` command does.

    ``detail`` may be the stored canonical JSON or an object (as the signer's
    ``audit --json`` prints it), which is put back into canonical form.
    ``after`` (seq, hash) checks a piece that continues from that entry instead.
    """
    offset, expected_prev = after if after is not None else (0, GENESIS)
    count = 0
    head = expected_prev
    bad: tuple[int, str] | None = None

    def fail(seq: int, problem: str) -> None:
        nonlocal bad
        if bad is None:
            bad = (seq, problem)

    for count, raw in enumerate(entries, start=1):
        item = asdict(raw) if isinstance(raw, Entry) else raw
        position = offset + count
        try:
            seq = int(item["seq"])
            at, event, detail = str(item["at"]), str(item["event"]), item["detail"]
            detail_json = detail if isinstance(detail, str) else canonical_detail(detail)
        except (KeyError, TypeError, ValueError):
            fail(position, f"line {position} is not a log entry")
            continue
        stored_hash, stored_prev = _hex32(item.get("hash")), _hex32(item.get("prev"))
        if seq != position:
            fail(seq, f"entry {position} is numbered {seq}")
        if stored_prev != expected_prev:
            fail(seq, f"entry {seq} does not follow entry {position - 1}")
        computed = entry_hash(stored_prev or GENESIS, seq, at, event, detail_json)
        if stored_hash != computed:
            fail(seq, f"entry {seq} was changed")
        # Follow the chain as written, so a break is reported once, where it is.
        expected_prev = stored_hash or computed
        head = expected_prev
    if bad is None:
        return Verification(entries=count, head=head.hex(), intact=True)
    return Verification(
        entries=count, head=head.hex(), intact=False, first_bad_seq=bad[0], problem=bad[1]
    )


def verify_tail(entries: Sequence[Mapping[str, Any] | Entry]) -> Verification:
    """Check the newest entries of a chain against each other (not against the
    entries before them, which are not here): each follows the one before it,
    and none was changed."""
    if not entries:
        return Verification(entries=0, head=GENESIS_HEX, intact=True)
    first = asdict(entries[0]) if isinstance(entries[0], Entry) else entries[0]
    try:
        after = (int(first["seq"]) - 1, _hex32(first["prev"]) or GENESIS)
    except (KeyError, TypeError, ValueError):
        after = (0, GENESIS)
    return verify(entries, after=after)


def next_entry(
    last: tuple[int, str] | None, event: str, detail: Mapping[str, Any], at: str
) -> Entry:
    """The entry that follows ``last`` (its seq and hash), or the first one."""
    seq, prev = (last[0] + 1, last[1]) if last else (1, GENESIS_HEX)
    detail_json = canonical_detail(detail)
    digest = entry_hash(bytes.fromhex(prev), seq, at, event, detail_json)
    return Entry(seq=seq, at=at, event=event, detail=detail_json, prev=prev, hash=digest.hex())


# -- in PostgreSQL --------------------------------------------------------------------------------


def audit_log_table(metadata: MetaData, name: str = "audit_log") -> Table:
    """The table. Its migration also makes it append-only: a trigger refuses
    UPDATE, DELETE and TRUNCATE (services/*/migrations/versions/0002_create_audit_log.py)."""
    return Table(
        name,
        metadata,
        Column("seq", BigInteger, primary_key=True, autoincrement=False),
        Column("at", String(32), nullable=False),
        Column("event", String(64), nullable=False),
        Column("detail", Text, nullable=False),
        Column("prev", String(64), nullable=False),
        Column("hash", String(64), nullable=False),
    )


class PgAuditLog:
    """One chain in one table. Appends are serialised by a transaction-scoped
    advisory lock, so two processes never write the same ``seq``."""

    def __init__(
        self, engine: AsyncEngine, table: Table, *, clock: Callable[[], float] = time.time
    ) -> None:
        self.engine = engine
        self.table = table
        self._clock = clock
        self._lock_key = f"audit:{table.schema}.{table.name}"

    async def append(
        self,
        event: str,
        detail: Mapping[str, Any] | None = None,
        *,
        using: AsyncSession | AsyncConnection | None = None,
    ) -> Entry:
        """Write the next entry: in its own transaction, or in ``using``'s, so that
        the entry is stored if and only if the change it describes is."""
        if using is not None:
            return await self._append(using, event, detail or {})
        async with self.engine.begin() as conn:
            return await self._append(conn, event, detail or {})

    async def _append(
        self, conn: AsyncSession | AsyncConnection, event: str, detail: Mapping[str, Any]
    ) -> Entry:
        table = self.table
        await conn.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": self._lock_key}
        )
        last = (
            await conn.execute(
                select(table.c.seq, table.c.hash).order_by(table.c.seq.desc()).limit(1)
            )
        ).one_or_none()
        entry = next_entry(
            (last.seq, last.hash) if last else None, event, detail, now_at(self._clock)
        )
        await conn.execute(table.insert().values(**asdict(entry)))
        return entry

    async def entries(self) -> list[Entry]:
        async with self.engine.connect() as conn:
            rows = (await conn.execute(select(self.table).order_by(self.table.c.seq))).all()
        return [Entry(**row._mapping) for row in rows]

    async def tail(self, limit: int = 50) -> list[Entry]:
        limit = max(1, min(limit, MAX_TAIL))
        async with self.engine.connect() as conn:
            rows = (
                await conn.execute(
                    select(self.table).order_by(self.table.c.seq.desc()).limit(limit)
                )
            ).all()
        return [Entry(**row._mapping) for row in reversed(rows)]

    async def last(self, event: str) -> Entry | None:
        async with self.engine.connect() as conn:
            row = (
                await conn.execute(
                    select(self.table)
                    .where(self.table.c.event == event)
                    .order_by(self.table.c.seq.desc())
                    .limit(1)
                )
            ).one_or_none()
        return Entry(**row._mapping) if row is not None else None

    async def verify(self) -> Verification:
        return verify(await self.entries())


class MemoryAuditLog:
    """The same chain in memory: for tests, and anything without a database."""

    def __init__(self, *, clock: Callable[[], float] = time.time) -> None:
        self.chain: list[Entry] = []
        self._clock = clock

    async def append(
        self, event: str, detail: Mapping[str, Any] | None = None, *, using: Any = None
    ) -> Entry:
        last = (self.chain[-1].seq, self.chain[-1].hash) if self.chain else None
        entry = next_entry(last, event, detail or {}, now_at(self._clock))
        self.chain.append(entry)
        return entry

    async def entries(self) -> list[Entry]:
        return list(self.chain)

    async def tail(self, limit: int = 50) -> list[Entry]:
        return self.chain[-max(1, min(limit, MAX_TAIL)) :]

    async def last(self, event: str) -> Entry | None:
        return next((entry for entry in reversed(self.chain) if entry.event == event), None)

    async def verify(self) -> Verification:
        return verify(self.chain)

    def events(self) -> list[str]:
        return [entry.event for entry in self.chain]


AuditLog = PgAuditLog | MemoryAuditLog


async def report(log: AuditLog, limit: int = 50) -> dict[str, Any]:
    """What ``/v1/audit`` shows of a chain: its verification and newest entries."""
    return {
        "chain": (await log.verify()).as_dict(),
        "entries": [entry.as_dict() for entry in await log.tail(limit)],
    }
