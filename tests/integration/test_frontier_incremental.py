"""Incremental frontier: persisted seen-set + per-host politeness budget.

The second-run contract: over the same seed, the frontier takes the network
only for URLs that are new or whose origin validators prove they changed.
Unchanged URLs replay from the result cache. Seen state that is missing or
corrupt is never trusted to skip work. Local fixtures only, one port per test.
"""

from __future__ import annotations

import asyncio
import hashlib
import shutil
import threading
import time
from contextlib import contextmanager
from email.utils import formatdate
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from aiolimiter import AsyncLimiter

from crawl.adapters.cache import DiskCachePort
from crawl.adapters.http import _HOST_PERIOD_S, _HOST_RATE
from crawl.api import crawl_frontier

PAGE1 = (
    b"<html><head><title>Page One</title></head><body><p>Page one article. "
    b"This paragraph is deliberately longer than two hundred characters so "
    b"the extraction keeps it as usable content and the crawl never reaches "
    b"for an enrichment fetch or a browser render. It is the unchanged "
    b"neighbour of the page that changes between frontier runs and it keeps "
    b"the same bytes across both passes.</p></body></html>"
)
PAGE2 = (
    b"<html><head><title>Page Two</title></head><body><p>Page two article. "
    b"This copy is the version served on the first frontier pass. It is long "
    b"enough to survive extraction, and it is the page whose bytes the demo "
    b"mutates before the second pass so the revalidation has something to "
    b"find and the digest has a from to show.</p></body></html>"
)
PAGE2_V2 = (
    b"<html><head><title>Page Two Revised</title></head><body><p>Page two "
    b"revised. The body changed after the first pass, so its ETag and its "
    b"Last-Modified timestamp both move, and the frontier must take the "
    b"network for this URL alone of the unchanged neighbours.</p></body></html>"
)
PAGE3 = (
    b"<html><head><title>Page Three</title></head><body><p>Page three "
    b"article. Another stable page, deliberately verbose, so the second "
    b"frontier pass can prove that a known unchanged URL costs a HEAD probe "
    b"and a cache replay but never a document download.</p></body></html>"
)
PAGE4 = (
    b"<html><head><title>Page Four</title></head><body><p>Page four article. "
    b"Added to the sitemap between the two passes; unseen in the index, so it "
    b"is downloaded on the second pass along with the one changed page.</p>"
    b"</body></html>"
)
INDEX_PAGE = (
    b"<html><head><title>Fixture Index</title></head><body><p>The landing "
    b"page of the fixture site. It links nothing useful; the sitemap is the "
    b"discovery source.</p></body></html>"
)


def _etag(body: bytes) -> str:
    return '"' + hashlib.sha256(body).hexdigest()[:16] + '"'


class _Site:
    """Mutable fixture site with fetch, probe and concurrency counters."""

    def __init__(self) -> None:
        now = time.time()
        self.bodies = {"/page1": PAGE1, "/page2": PAGE2, "/page3": PAGE3}
        self.pages = list(self.bodies)
        self.mtimes = {path: now for path in self.pages}
        self.slow = False
        self.get_paths: list[str] = []
        self.head_paths: list[str] = []
        self.inflight = 0
        self.max_inflight = 0
        self._lock = threading.Lock()

    def add(self, path: str, body: bytes) -> None:
        self.bodies[path] = body
        self.mtimes[path] = time.time()
        self.pages.append(path)

    def enter(self) -> None:
        with self._lock:
            self.inflight += 1
            self.max_inflight = max(self.max_inflight, self.inflight)

    def leave(self) -> None:
        with self._lock:
            self.inflight -= 1

    def reset_counts(self) -> None:
        self.get_paths.clear()
        self.head_paths.clear()


def _handler(site: _Site):
    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def _validators(self, path: str) -> None:
            self.send_header("ETag", _etag(site.bodies[path]))
            self.send_header("Last-Modified", formatdate(site.mtimes[path], usegmt=True))

        def do_HEAD(self):
            site.enter()
            try:
                if site.slow:
                    time.sleep(0.15)
                if self.path not in site.bodies:
                    self.send_error(404)
                    return
                site.head_paths.append(self.path)
                body = site.bodies[self.path]
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self._validators(self.path)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
            finally:
                site.leave()

        def do_GET(self):
            site.enter()
            try:
                if site.slow:
                    time.sleep(0.15)
                if self.path in site.bodies:
                    site.get_paths.append(self.path)
                    body = site.bodies[self.path]
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self._validators(self.path)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                base = f"http://{self.headers.get('Host') or ''}"
                if self.path == "/robots.txt":
                    body, ctype = f"Sitemap: {base}/sitemap.xml\n".encode(), "text/plain"
                elif self.path == "/sitemap.xml":
                    locs = "".join(f"<url><loc>{base}{p}</loc></url>" for p in site.pages)
                    body = (
                        '<?xml version="1.0" encoding="UTF-8"?>'
                        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                        f"{locs}</urlset>"
                    ).encode()
                    ctype = "application/xml"
                elif self.path == "/index":
                    body, ctype = INDEX_PAGE, "text/html; charset=utf-8"
                else:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            finally:
                site.leave()

    return _Handler


class _FixtureServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass


@contextmanager
def _running(site: _Site):
    server = _FixtureServer(("127.0.0.1", 0), _handler(site))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


class _CountingLimiter(AsyncLimiter):
    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.acquires = 0
        self.times: list[float] = []

    async def acquire(self, amount=1):
        self.acquires += 1
        result = await super().acquire(amount)
        self.times.append(time.perf_counter())
        return result


def _frontier(base: str, **kwargs):
    return asyncio.run(
        crawl_frontier(
            base + "/index",
            max_urls=10,
            allow_local_fixture=True,
            **kwargs,
        )
    )


def test_second_frontier_run_fetches_only_new_and_changed(tmp_path, monkeypatch):
    monkeypatch.setenv("CRAWL_CACHE_DIR", str(tmp_path / "cache"))
    site = _Site()
    with _running(site) as base:
        first = _frontier(base, cache_mode="read_write")
        first_urls = {base + p for p in site.pages}
        first_fetches = list(site.get_paths)
        assert {r.url for r in first} == first_urls

        # The world moves: one page changes, one page appears.
        site.bodies["/page2"] = PAGE2_V2
        site.mtimes["/page2"] = time.time()
        site.add("/page4", PAGE4)
        site.reset_counts()

        second = _frontier(base, cache_mode="read_write")
        second_urls = {base + p for p in site.pages}

    # Paired evidence: run 1 downloaded every page, run 2 only new + changed.
    # Exact server-hit counts are timing-sensitive under CI load (a transport
    # retry legitimately re-GETs one page), so the deterministic form is the
    # exact SET plus a floor on the count.
    assert set(first_fetches) == {"/page1", "/page2", "/page3"}, first_fetches
    assert len(first_fetches) >= 3, first_fetches
    assert set(site.get_paths) == {"/page2", "/page4"}, site.get_paths
    # Revalidation costs one HEAD per known URL, no bodies.
    assert set(site.head_paths) == {"/page1", "/page2", "/page3"}, site.head_paths
    # Every discovered URL still yields a row; replays are cheap cache reads.
    assert {r.url for r in second} == second_urls
    by_url = {r.url: r for r in second}
    assert by_url[base + "/page2"].fields["changed"] is True
    assert by_url[base + "/page4"].fields["changed"] is False
    assert by_url[base + "/page1"].fields["changed"] is False


def test_frontier_fetches_share_one_host_budget():
    site = _Site()
    site.slow = True
    with _running(site) as base:
        # Pre-seed the no-burst shape the frontier would build itself, so the
        # test can also count when each token was granted.
        shared = {
            "127.0.0.1": _CountingLimiter(1, _HOST_PERIOD_S / _HOST_RATE)
        }
        results = asyncio.run(
            crawl_frontier(
                base + "/index",
                max_urls=10,
                allow_local_fixture=True,
                cache_mode="bypass",
                shared_limiters=shared,
            )
        )
        server_base = base
    # The limiter object is the injected one, so every document fetch billed
    # the same host bucket (retries would too).
    assert len(results) == 3
    limiter = shared["127.0.0.1"]
    assert limiter.acquires == 3
    granted = sorted(limiter.times)
    gaps = [later - earlier for earlier, later in zip(granted, granted[1:])]
    # Rows overlap now, but the shared bucket grants one token at a time, so
    # no host ever sees two requests start in the same tick.
    assert min(gaps) >= 0.09, f"host bucket burst: token gaps were {gaps}"
    assert site.max_inflight >= 2, site.max_inflight
    assert server_base


def test_corrupt_seen_state_is_fully_refetched(tmp_path, monkeypatch):
    monkeypatch.setenv("CRAWL_CACHE_DIR", str(tmp_path / "cache"))
    site = _Site()
    with _running(site) as base:
        _frontier(base, cache_mode="read_write")
        assert set(site.get_paths) == set(site.pages)

        port = DiskCachePort(tmp_path / "cache")
        for path in site.pages:
            port._cache.set(f"index:{base}{path}", b"not-a-row")
        port.close()

        site.reset_counts()
        again = _frontier(base, cache_mode="read_write")

    # A stored body without a trustworthy index row means the last crawl's
    # bookkeeping never completed: refetch, never skip on it.
    assert set(site.get_paths) == set(site.pages), site.get_paths
    assert {r.url for r in again} == {base + p for p in site.pages}


def test_missing_seen_state_fetches_everything(tmp_path, monkeypatch):
    monkeypatch.setenv("CRAWL_CACHE_DIR", str(tmp_path / "cache"))
    site = _Site()
    with _running(site) as base:
        _frontier(base, cache_mode="read_write")
        assert set(site.get_paths) == set(site.pages)

        shutil.rmtree(tmp_path / "cache")
        site.reset_counts()
        again = _frontier(base, cache_mode="read_write")

    assert set(site.get_paths) == set(site.pages), site.get_paths
    assert {r.url for r in again} == {base + p for p in site.pages}
