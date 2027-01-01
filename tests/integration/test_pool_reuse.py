"""Pool reuse: caller-owned caches, the second call must not re-pay spawn."""

import asyncio
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from crawl.api import crawl_many
from crawl.schema import CrawlRequest


@pytest.fixture
def body_server():
    routes: dict[str, bytes] = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = routes.get(self.path.split("?")[0])
            if body is None:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    yield routes, base
    server.shutdown()
    server.server_close()


def _page(title):
    return (
        "<html><head><title>" + title + "</title></head><body>"
        + ("<p>enough prose for the extractor to accept this page as usable content.</p>" * 8)
        + "</body></html>"
    ).encode()


def _many(base, paths, workers, cache):
    reqs = [CrawlRequest(
        schema_version=1,
        url=f"{base}{p}{'&' if '?' in p else '?'}n={i}",
        request_id=f"pool-{i}", deadline_s=30, cache_mode="bypass",
        allow_local_fixture=True,
    ) for i, p in enumerate(paths)]
    start = time.perf_counter()
    results = asyncio.run(crawl_many(reqs, worker_mode="persistent",
                                     max_workers=workers, pool_cache=cache))
    return results, (time.perf_counter() - start) * 1000


def _max_tasks():
    from crawl import config
    return config.MAX_TASKS_PER_WORKER


def test_pool_reused_across_calls_within_one_cache(body_server):
    routes, base = body_server
    routes["/a"] = _page("A")
    routes["/a?x=1"] = _page("A1")
    routes["/b"] = _page("B")
    routes["/b?x=1"] = _page("B1")
    cache: dict = {}
    key = (2, _max_tasks())

    r1, ms1 = _many(base, ["/a", "/a?x=1"], 2, cache)
    assert all(r.status == "ok" for r in r1), [r.errors for r in r1]
    pool1 = cache[key][1]

    r2, ms2 = _many(base, ["/b", "/b?x=1"], 2, cache)
    assert all(r.status == "ok" for r in r2), [r.errors for r in r2]
    assert cache[key][1] is pool1, (
        "the second call must reuse the same pool, not build a new one"
    )
    # the reused call skips the child spawn tax: it must not be slower
    # than the first (which paid it), with margin for scheduler noise
    assert ms2 <= ms1 * 1.5, f"reuse regressed: {ms1:.0f} -> {ms2:.0f} ms"


def test_no_cache_stays_fresh_per_call(body_server):
    """Without a pool_cache the old behavior holds: one pool per call."""
    import crawl.api

    routes, base = body_server
    routes["/a"] = _page("A")
    r, _ = _many(base, ["/a"], 2, None)
    assert all(x.status == "ok" for x in r)
    assert not hasattr(crawl.api, "_WORKER_POOLS")


def test_env_change_recycles_the_pool(body_server, monkeypatch):
    routes, base = body_server
    routes["/a"] = _page("A")
    cache: dict = {}
    key = (2, _max_tasks())
    _many(base, ["/a"], 2, cache)
    first = cache[key][1]
    monkeypatch.setenv("CRAWL_IMPERSONATE", "chrome120")
    _many(base, ["/a?r=1"], 2, cache)
    second = cache[key][1]
    assert second is not first, "an env change must recycle the pool"


def test_different_worker_counts_get_their_own_pool(body_server):
    routes, base = body_server
    routes["/a"] = _page("A")
    cache: dict = {}
    _many(base, ["/a"], 2, cache)
    _many(base, ["/a?z=1", "/a?z=2"], 4, cache)
    assert (2, _max_tasks()) in cache
    assert (4, _max_tasks()) in cache
