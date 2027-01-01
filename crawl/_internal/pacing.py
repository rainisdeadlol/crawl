"""Per-host pacing with caller-owned state.

``tests/state/test_no_hidden_state.py`` rejects module-level dicts, so there is
no process-wide limiter registry here. The crawl owns one dict and passes it to
every ``HttpFetchPort`` via ``shared_limiters``; without it each port gets a
private bucket and the host's rate limit is multiplied by the port count.
"""

from aiolimiter import AsyncLimiter


def limiter_for(
    host: str,
    rate: float,
    period: float,
    *,
    registry: dict[str, AsyncLimiter],
) -> AsyncLimiter:
    """Return the host's bucket, creating it in ``registry`` on first use."""
    limiter = registry.get(host)
    if limiter is None:
        # The frontier runs rows in one loop now, so a bucket sized like the
        # rate would fire `rate` requests at a host in the same tick. One
        # token at a time keeps the same average and removes the burst.
        limiter = AsyncLimiter(1, period / rate)
        registry[host] = limiter
    return limiter
