"""Minimal async load generator for the gateway (no extra dependencies).

    python -m tests.load.gateway_load --requests 2000 --concurrency 50
    python -m tests.load.gateway_load --path /health/system   # fan-out heavy

Reports throughput and latency percentiles. Later phases replace this with
Locust scenarios (transfer bursts, hot accounts, retry storms).
"""

from __future__ import annotations

import argparse
import asyncio
import statistics
import time

import httpx

from scripts.owner_token import MISSING, auth_headers


async def worker(
    client: httpx.AsyncClient, path: str, queue: asyncio.Queue, latencies: list, errors: list
) -> None:
    while True:
        try:
            queue.get_nowait()
        except asyncio.QueueEmpty:
            return
        started = time.perf_counter()
        try:
            response = await client.get(path)
            if response.status_code >= 400:
                errors.append(response.status_code)
        except httpx.HTTPError as exc:
            errors.append(type(exc).__name__)
        latencies.append((time.perf_counter() - started) * 1000)


def percentile(values: list[float], pct: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * pct / 100))]


async def run(base_url: str, path: str, total: int, concurrency: int) -> None:
    queue: asyncio.Queue = asyncio.Queue()
    for _ in range(total):
        queue.put_nowait(None)
    latencies: list[float] = []
    errors: list = []
    limits = httpx.Limits(max_connections=concurrency)
    async with httpx.AsyncClient(
        base_url=base_url, headers=auth_headers(), limits=limits, trust_env=False
    ) as client:
        started = time.perf_counter()
        await asyncio.gather(
            *(worker(client, path, queue, latencies, errors) for _ in range(concurrency))
        )
        elapsed = time.perf_counter() - started

    print(f"GET {base_url}{path}  requests={total} concurrency={concurrency}")
    print(f"  throughput : {total / elapsed:,.0f} req/s ({elapsed:.2f}s)")
    print(
        f"  latency ms : p50={percentile(latencies, 50):.1f} p95={percentile(latencies, 95):.1f} "
        f"p99={percentile(latencies, 99):.1f} mean={statistics.mean(latencies):.1f}"
    )
    print(f"  errors     : {len(errors)}" + (f" {sorted(set(map(str, errors)))}" if errors else ""))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--path", default="/v1/accounts?limit=10")
    parser.add_argument("--requests", type=int, default=1000)
    parser.add_argument("--concurrency", type=int, default=25)
    args = parser.parse_args()
    if not auth_headers():
        raise SystemExit(MISSING)
    asyncio.run(run(args.base_url, args.path, args.requests, args.concurrency))


if __name__ == "__main__":
    main()
