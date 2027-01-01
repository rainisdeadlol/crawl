from __future__ import annotations

import asyncio
import json
import logging
import os
import tempfile
from collections.abc import Iterable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from crawl import appconfig, config
from crawl._internal.url import normalize
from crawl.adapters.browser import BrowserHolder
from crawl.adapters.cache import default_cache_port
from crawl.adapters.discovery import SitemapDiscoveryPort
from crawl.adapters.http import HttpFetchPort, SessionPool, _new_client
from crawl.net import is_public_host
from crawl.pipeline import run
from crawl.pool import WorkerPool
from crawl.resources import resource_scope
from crawl.schema import CacheMode, CrawlRequest, CrawlResult, WorkerMode, error_result
from crawl.state import CrawlContext

logger = logging.getLogger(__name__)

__all__ = ["crawl", "crawl_many", "crawl_frontier"]


async def crawl(
    request: CrawlRequest,
    shared_limiters: dict[str, Any] | None = None,
    *,
    browser_holder: BrowserHolder | None = None,
    client: Any | None = None,
    pool: Any | None = None,
    dns_cache: Any | None = None,
) -> CrawlResult:
    result: CrawlResult | None = None
    for attempt in range(2 if request.retry_on_error else 1):
        async with resource_scope(request.request_id) as scope:
            ctx = CrawlContext(request_id=request.request_id)
            ctx.events_log_path = (
                Path(tempfile.gettempdir()) / "crawl-events" / f"{request.request_id}.jsonl"
            )
            try:
                # browser_holder rides only when present: with None the call
                # keeps the pre-holder shape (run() mocks stay compatible).
                run_kwargs: dict[str, Any] = {"shared_limiters": shared_limiters}
                if browser_holder is not None:
                    run_kwargs["browser_holder"] = browser_holder
                # Only pass a pool when the caller supplied one (old-signature
                # run() doubles stay byte-compatible).
                if pool is not None:
                    run_kwargs["pool"] = pool
                elif client is not None:
                    # Legacy shared-client callers get a one-session pool so
                    # their injected client keeps working through the new path.
                    run_kwargs["pool"] = SessionPool(1, lambda: client)
                if dns_cache is not None:
                    run_kwargs["dns_cache"] = dns_cache
                result = await run(request, ctx, scope, **run_kwargs)
            finally:
                ctx.persist_events()
                ctx.release_all()
        if (
            request.retry_on_error
            and attempt == 0
            and (result.status != "ok" or not str(result.fields.get("text") or "").strip())
            # a permanent failure class (the name does not resolve) cannot
            # flip on a second attempt: the blind review measured 33.6 s on a
            # nonexistent domain, half of it the repeat
            and not any("Could not resolve" in str(e) for e in (result.errors or []))
        ):
            continue
        if attempt > 0:
            result.fields["attempts"] = attempt + 1
        elif "attempts" not in result.fields:
            result.fields["attempts"] = 1
        return result
    raise RuntimeError("crawl made no attempt")


def run_with_diagnostics(coro):
    """asyncio.run, with slow-callback diagnostics when CRAWL_LOOP_DEBUG=1.

    Stolen from zuvloop's built-in loop instrumentation (the one idea worth
    taking from the loop investigation): debug mode logs every callback that
    overruns loop.slow_callback_duration (default 100 ms), which surfaces
    loop-blocking stalls that cProfile cannot see inside batch workers.
    """
    debug = appconfig.env_flag("CRAWL_LOOP_DEBUG")
    return asyncio.run(coro, debug=debug)


def _crawl_one(
    request: CrawlRequest,
    shared_limiters: dict[str, Any] | None = None,
    browser_holder: BrowserHolder | None = None,
) -> CrawlResult:
    # Runs in a pool worker; the holder carries the worker's loop so its
    # loop-pinned launcher survives across tasks. No holder keeps the
    # original one-loop-per-task behavior.
    coro = crawl(
        request, shared_limiters=shared_limiters, browser_holder=browser_holder
    )
    if browser_holder is None:
        return run_with_diagnostics(coro)
    return browser_holder.run(coro)


async def crawl_many(
    requests: Iterable[CrawlRequest],
    *,
    worker_mode: WorkerMode = "persistent",
    max_workers: int = config.MAX_WORKERS,
    shared_limiters: dict[str, Any] | None = None,
    pool: Any | None = None,
    dns_cache: Any | None = None,
    pool_cache: dict | None = None,
) -> list[CrawlResult]:
    """Crawl many URLs in recycled worker processes, one result per request.

    ``fresh`` retires a worker after every URL; ``persistent`` reuses it up to
    the recycle ceiling. Either way no module-level state survives, so the two
    modes must agree (see the cold/warm equivalence gate).

    Identical rows (same url, mode, deadline, query, consent) fly once
    (single-flight, crawler-buddy's cache contract) and duplicate positions
    return the SHARED result object, so callers must not mutate one row
    in place expecting the others to stay unchanged.
    """
    reqs = list(requests)
    if not reqs:
        return []
    # single-flight: identical rows crawl once, positions expand at the end
    reqs, slots = _dedupe_requests(reqs)
    if shared_limiters is not None:
        # A caller-injected registry must be the SAME object across rows.
        # Worker processes get pickle copies, so run in-process here. Rows
        # share one session pool and start together; the per-host bucket
        # decides how fast requests actually leave.
        if pool is None:
            pool = SessionPool(
                config.MAX_WORKERS * 2,
                lambda: _new_client(max(r.deadline_s for r in reqs)),
            )
        if dns_cache is None:
            dns_cache = {}
        raw: list[object] = list(
            await asyncio.gather(
                *(
                    crawl(
                        r,
                        shared_limiters=shared_limiters,
                        pool=pool,
                        dns_cache=dns_cache,
                    )
                    for r in reqs
                ),
                return_exceptions=True,
            )
        )
        # Sequential rows never swallowed cancellation, so keep it out of the
        # error_result conversion below.
        for outcome in raw:
            if isinstance(outcome, asyncio.CancelledError):
                raise outcome
    else:
        max_tasks = 1 if worker_mode == "fresh" else config.MAX_TASKS_PER_WORKER
        workers = _reusable_pool(max_workers=min(max_workers, config.MAX_WORKERS),
                                 max_tasks=max_tasks, cache=pool_cache)
        # a caller-owned cache keeps the pool alive across calls (warm
        # workers, warm browsers); without one the pool closes here, the
        # old per-call lifecycle, so nothing leaks
        try:
            tasks = [workers.submit(_crawl_one, r, timeout=r.deadline_s) for r in reqs]
            raw = await asyncio.gather(*tasks, return_exceptions=True)
        finally:
            if pool_cache is None:
                await workers.aclose()
    results: list[CrawlResult] = []
    for request, outcome in zip(reqs, raw):
        if isinstance(outcome, CrawlResult):
            results.append(outcome)
        else:
            results.append(error_result(request, [str(outcome)]))
    # expand single-flight duplicates back to the caller's row order
    return [results[slot] for slot in slots]


def _dedupe_requests(reqs: list[CrawlRequest]) -> tuple[list[CrawlRequest], list[int]]:
    """Unique rows in first-seen order plus a mapping back per input position.

    The key is every field that can change the result; request_id is an
    identifier, not behavior, so two rows differing only there share one
    crawl. Duplicate positions map to the first occurrence's index.
    """
    first_index: dict[tuple, int] = {}
    unique: list[CrawlRequest] = []
    slots: list[int] = []
    for request in reqs:
        key = (
            request.schema_version, request.url, request.cache_mode,
            request.deadline_s, request.allow_local_fixture, request.query,
            request.retry_on_error, request.consent,
        )
        index = first_index.setdefault(key, len(unique))
        if index == len(unique):
            unique.append(request)
        slots.append(index)
    return unique, slots


# Pool reuse is CALLER-OWNED state (the no-module-state rule bans a
# runtime-level cache): pass ``pool_cache`` (any dict) to crawl_many and
# pools are get-or-created inside it, keyed (max_workers, max_tasks) with
# a CRAWL_* env signature - workers inherit the parent's environment at
# spawn, so an env change recycles the pool instead of serving stale
# config. Locky's reusable-executor idea over pebble; the caller owns
# the lifecycle (drop the dict, lose the pools).


def _env_signature() -> tuple[tuple[str, str], ...]:
    return tuple(sorted(
        (k, v) for k, v in os.environ.items() if k.startswith("CRAWL_")
    ))


def _reusable_pool(max_workers: int, max_tasks: int,
                   cache: dict | None) -> WorkerPool:
    if cache is None:
        return WorkerPool(max_workers=max_workers, max_tasks=max_tasks)
    key = (max_workers, max_tasks)
    signature = _env_signature()
    cached = cache.get(key)
    if cached is not None and cached[0] == signature:
        return cached[1]
    if cached is not None:
        # the environment moved on: workers hold the old one at spawn
        try:
            cached[1]._shutdown()
        except Exception:  # noqa: BLE001 - a dead pool must not block a new one
            pass
    pool = WorkerPool(max_workers=max_workers, max_tasks=max_tasks)
    cache[key] = (signature, pool)
    return pool


async def _frontier_cache_modes(
    urls: list[str],
    *,
    allow_local_fixture: bool,
    deadline_s: float,
    limiters: dict[str, Any],
    dns_cache: dict[str, Any] | None = None,
) -> dict[str, CacheMode]:
    """Cache mode per URL: refetch what is new or proven changed, replay the rest.

    The index row is the persisted seen-set. A URL with a stored body but no
    trustworthy index row means the last crawl never finished its
    bookkeeping, so it is refetched; a fully empty cache falls back to
    ``read_write``. Seen URLs carrying origin validators are revalidated with
    one HEAD: a differing ETag (or Last-Modified when that is all the origin
    exposes) proves a change and forces ``miss_only``. Nothing comparable
    means replay, never a guess, because the monitor recipe uses
    ``miss_only`` when every URL must be checked.
    """
    cache = default_cache_port()
    try:
        probe = HttpFetchPort(
            allow_local_fixture=allow_local_fixture,
            timeout=deadline_s,
            shared_limiters=limiters,
            dns_cache=dns_cache,
        )
        modes: dict[str, CacheMode] = {}
        for url in urls:
            index = cache.index_get(url)
            if index is None:
                # A fetch row without an index row is an incomplete crawl,
                # not a fresh URL: refetch it instead of replaying stale data.
                modes[url] = "miss_only" if cache.get(url) is not None else "read_write"
                continue
            stored = index.get("validators") or {}
            if not stored:
                # The origin cannot be revalidated cheaply, so read_write's
                # existing replay is the honest, unchanged behavior.
                modes[url] = "read_write"
                continue
            origin = await probe.head(url)
            common = set(stored) & set(origin)
            key = (
                "etag"
                if "etag" in common
                else "last-modified" if "last-modified" in common else None
            )
            modes[url] = (
                "miss_only"
                if key is not None and stored[key] != origin[key]
                else "read_write"
            )
        return modes
    finally:
        cache.close()


async def crawl_frontier(
    seed: str,
    *,
    max_urls: int = 100,
    depth: int = 0,
    consent: str = "standard",
    worker_mode: WorkerMode = "persistent",
    max_workers: int = config.MAX_WORKERS,
    deadline_s: float = config.DEADLINE_S,
    cache_mode: CacheMode = "read_write",
    allow_local_fixture: bool = False,
    respect_robots: bool = True,
    retry_on_error: bool = True,
    shared_limiters: dict[str, Any] | None = None,
    checkpoint_path: str | None = None,
) -> list[CrawlResult]:
    """Discover URLs from a seed (sitemap/RSS/robots) and crawl up to ``max_urls``.

    When ``checkpoint_path`` is set, the crawl state (the queued and seen
    URL sets) is written there after every round; if that file already
    exists at call time, the crawl resumes from it instead of re-discovering
    from the seed, so an interrupted long crawl continues where it stopped
    rather than starting over. The prior run's result objects are not part
    of the checkpoint; finished pages come back from the cache instead.

    The discovery adapter is same-origin guarded and bounded, so a hostile sitemap
    cannot point the crawler at private addresses or run away. Robots.txt rules
    gate every URL handed to the crawler, the seed fallback included; pass
    ``respect_robots=False`` to opt out. If the seed yields no sitemap, the seed
    itself is crawled.

    ``depth`` follows links found in crawled pages: 0 (the default) crawls the
    seed's discovered set only; N adds N rounds, same-origin and robots-gated,
    still bounded by ``max_urls``.
    """
    parsed = urlsplit(seed)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("frontier seed must be an http(s) URL with a host")
    if not allow_local_fixture and not is_public_host(parsed.hostname, resolve=True):
        raise ValueError("frontier seed must be a public address")

    checkpoint: dict[str, Any] | None = None
    if checkpoint_path and os.path.isfile(checkpoint_path):
        try:
            with open(checkpoint_path, encoding="utf-8") as fh:
                loaded = json.load(fh)
            if isinstance(loaded, dict) and isinstance(loaded.get("pending"), list):
                checkpoint = loaded
        except (OSError, ValueError):
            checkpoint = None

    results: list[CrawlResult] = []
    if checkpoint is not None:
        # resume: the prior run's queue and seen set replace discovery
        pending = [str(u) for u in checkpoint["pending"]]
        seen = {str(u) for u in checkpoint.get("seen") or []} | set(pending)
        urls = pending[:max_urls]
    else:
        max_docs = max(16, 4 * max_urls + 8)
        discovery = SitemapDiscoveryPort(
            max_urls=max_urls, max_docs=max_docs, respect_robots=respect_robots
        )
        urls = await asyncio.to_thread(discovery.urls, seed)
        if not urls:
            urls = [normalize(seed)]
        # One policy path for discovered URLs and the seed fallback alike; the
        # off switch lives in the port, so both settings run the same wiring.
        urls = await asyncio.to_thread(lambda: [u for u in urls if discovery.allowed(u)])
        urls = urls[:max_urls]
    # One host bucket for the whole frontier: the revalidation probes draw
    # from it and so do every document fetch, retries included. The registry
    # is caller-owned or a fresh dict, never module state.
    limiters = shared_limiters if shared_limiters is not None else {}
    # One DNS answer set for the whole frontier: the revalidation probes
    # resolve every seen URL and so does every document fetch, so they must
    # share the same caller-owned TTL dict.
    dns_cache: dict[str, Any] = {}
    modes: dict[str, CacheMode] = {}
    if cache_mode == "read_write":
        modes = await _frontier_cache_modes(
            urls,
            allow_local_fixture=allow_local_fixture,
            deadline_s=deadline_s,
            limiters=limiters,
            dns_cache=dns_cache,
        )
    results: list[CrawlResult] = []
    if checkpoint is None:
        pending = list(urls)
        seen = set(urls)
    cursor = 0
    host = (parsed.hostname or "").lower()
    rounds = 0
    while cursor < len(pending) and len(results) < max_urls:
        batch = pending[cursor:cursor + (max_urls - len(results))]
        cursor += len(batch)
        requests = [
            CrawlRequest(
                schema_version=1,
                url=url,
                request_id=f"fr-{len(results) + i}",
                deadline_s=deadline_s,
                cache_mode=modes.get(url, cache_mode),
                allow_local_fixture=allow_local_fixture,
                retry_on_error=retry_on_error,
                consent=consent,
            )
            for i, url in enumerate(batch)
        ]
        # Pass the same registry object to every row: worker processes get pickle
        # copies, so crawl_many runs these rows in-process and the bucket is real.
        rows = await crawl_many(
            requests,
            worker_mode=worker_mode,
            max_workers=max_workers,
            shared_limiters=limiters,
            dns_cache=dns_cache,
        )
        results.extend(rows)
        if rounds >= depth:
            break
        rounds += 1
        discovered: list[str] = []
        for row in rows:
            link_pool = list(row.fields.get("links") or [])
            # A fetched OpenAPI/Swagger document declares GET routes that
            # link discovery never sees; its inline JavaScript declares more
            # (fetch/axios/XHR/location). Both join the queue under the same
            # same-origin and robots gates as every other discovered link.
            link_pool.extend(row.fields.get("api_endpoints") or [])
            link_pool.extend(row.fields.get("js_endpoints") or [])
            for link in link_pool:
                try:
                    parts = urlsplit(str(link))
                except ValueError:
                    continue
                if parts.scheme not in {"http", "https"}:
                    continue
                if (parts.hostname or "").lower() != host:
                    continue
                candidate = normalize(str(link))
                if candidate not in seen:
                    seen.add(candidate)
                    discovered.append(candidate)
        if discovered:
            allowed = await asyncio.to_thread(
                lambda: [u for u in discovered if discovery.allowed(u)]
            )
            pending.extend(allowed)
        if checkpoint_path and os.path.dirname(checkpoint_path):
            # durable progress: the surviving queue plus everything seen, so
            # an interrupted crawl resumes instead of restarting
            try:
                with open(checkpoint_path, "w", encoding="utf-8") as fh:
                    json.dump(
                        {"pending": pending[cursor:], "seen": sorted(seen)}, fh
                    )
            except OSError as exc:
                logger.warning("checkpoint write failed: %s", exc)
    # The frontier's discovered set is derived
    # from the seed, not from the page body, so one list serves every row.
    sub_pages = [row.url for row in results] if depth > 0 else list(urls)
    for result in results:
        result.fields["sub_pages"] = sub_pages
    return results
