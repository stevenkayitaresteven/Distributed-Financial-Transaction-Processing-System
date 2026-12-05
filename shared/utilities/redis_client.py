"""Redis client construction and health probing."""

from __future__ import annotations

from typing import Any

from redis.asyncio import Redis


def create_redis(url: str) -> Redis:
    return Redis.from_url(
        url,
        decode_responses=True,
        socket_connect_timeout=2,
        health_check_interval=30,
        # Pin RESP2 so stream replies have the same shape on every server version.
        protocol=2,
    )


async def redis_ping(client: Redis) -> dict[str, Any]:
    await client.ping()
    info = await client.info("server")
    persistence = await client.info("persistence")
    return {
        "redis_version": info.get("redis_version"),
        # Streams carry financial events: confirm the broker persists them.
        "aof_enabled": bool(persistence.get("aof_enabled")),
    }
