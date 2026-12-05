"""In-memory stand-ins for Redis, recording the calls the code under test makes."""

from __future__ import annotations

from typing import Any


class FakeRedis:
    def __init__(self) -> None:
        self.acked: list[tuple[str, str, str]] = []
        self.added: list[tuple[str, dict[str, Any]]] = []
        self.hashes: dict[str, dict[str, str]] = {}
        self.expiries: dict[str, int] = {}

    async def xack(self, stream: str, group: str, *ids: str) -> int:
        for message_id in ids:
            self.acked.append((stream, group, message_id))
        return len(ids)

    async def xadd(self, stream: str, fields: dict[str, Any], **_kwargs: Any) -> str:
        self.added.append((stream, fields))
        return f"{len(self.added)}-0"

    async def hsetnx(self, key: str, field: str, value: str) -> int:
        bucket = self.hashes.setdefault(key, {})
        if field in bucket:
            return 0
        bucket[field] = value
        return 1

    async def expire(self, key: str, seconds: int) -> bool:
        self.expiries[key] = seconds
        return True
