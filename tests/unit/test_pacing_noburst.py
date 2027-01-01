"""No-burst host pacing for the concurrent frontier.

The frontier now runs rows in one event loop, so a shared bucket with
capacity 8 would fire eight requests at a host in the same tick. The bucket
keeps the measured 8/s average but grants one token at a time.
"""
from __future__ import annotations

import asyncio
import time

from crawl._internal.pacing import limiter_for
from crawl.adapters.http import HttpFetchPort


def test_host_bucket_is_capacity_one_at_the_same_average_rate():
    registry = {}
    limiter = limiter_for("host.test", 8.0, 1.0, registry=registry)

    assert limiter.max_rate == 1
    assert limiter.time_period == 0.125
    assert limiter._rate_per_sec == 8.0


def test_one_bucket_per_host_when_ports_race_to_create_it():
    async def main():
        registry = {}
        ports = [HttpFetchPort(shared_limiters=registry) for _ in range(12)]
        await asyncio.sleep(0)
        return registry, [port._limiter_for("https://host.test/x") for port in ports]

    registry, created = asyncio.run(main())
    assert set(registry) == {"host.test"}
    assert len({id(bucket) for bucket in created}) == 1


def test_bucket_grants_no_burst_under_concurrent_acquires():
    async def main():
        registry = {}
        limiter = limiter_for("host.test", 8.0, 1.0, registry=registry)
        granted: list[float] = []

        async def grab():
            await limiter.acquire()
            granted.append(time.perf_counter())

        await asyncio.gather(*(grab() for _ in range(4)))
        return granted

    granted = sorted(asyncio.run(main()))
    gaps = [later - earlier for earlier, later in zip(granted, granted[1:])]

    assert min(gaps) >= 0.09, f"bucket burst: gaps were {gaps}"
    assert granted[-1] - granted[0] >= 0.30
