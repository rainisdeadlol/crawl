"""Field identity and politeness gates for the concurrent frontier.

The identity test pins what the sequential frontier produced, so the
concurrent path has to reproduce it exactly: same URL set, same result
order, same extracted fields. The concurrency test then proves the rows
actually overlap while the shared host bucket still starts logical requests
no faster than 8/s; hedged duplicates are counted as load, not starts.
Local fixtures only.
"""
from __future__ import annotations

import asyncio
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from crawl.adapters.discovery import SitemapDiscoveryPort
from crawl.api import crawl_frontier, crawl_many
from crawl.schema import CrawlRequest

PAGES = 8
PAGE_DELAY_S = 0.25
NS = "http://www.sitemaps.org/schemas/sitemap/0.9"
PAGE = (
    b"<html><head><title>Frontier Identity Page</title></head><body><p>"
    b"Identity fixture article. This paragraph is long enough to survive "
    b"extraction and short enough that no row reaches for a browser render, "
    b"so every row in the battery compares byte for byte.</p></body></html>"
)


class _Site:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.page_paths: set[str] = set()
        self.starts: list[tuple[str, float]] = []
        self.inflight = 0
        self.max_inflight = 0

    def enter(self, path: str) -> None:
        with self.lock:
            self.page_paths.add(path)
            self.starts.append((path, time.perf_counter()))
            self.inflight += 1
            self.max_inflight = max(self.max_inflight, self.inflight)

    def leave(self) -> None:
        with self.lock:
            self.inflight -= 1

    def reset(self) -> None:
        with self.lock:
            self.page_paths.clear()
            self.starts.clear()
            self.inflight = 0
            self.max_inflight = 0


def _handler(site: _Site):
    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            base = f"http://127.0.0.1:{self.server.server_address[1]}"
            if self.path == "/robots.txt":
                body, ctype = f"Sitemap: {base}/sitemap.xml\n".encode(), "text/plain"
            elif self.path == "/sitemap.xml":
                locs = "".join(f"<url><loc>{base}/page{i}</loc></url>" for i in range(PAGES))
                body = (
                    f'<?xml version="1.0"?><urlset xmlns="{NS}">{locs}</urlset>'
                ).encode()
                ctype = "application/xml"
            elif self.path.startswith("/page"):
                body, ctype = PAGE, "text/html; charset=utf-8"
            else:
                self.send_error(404)
                return
            if self.path.startswith("/page"):
                site.enter(self.path)
            try:
                time.sleep(PAGE_DELAY_S)
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            finally:
                if self.path.startswith("/page"):
                    site.leave()

    return _Handler


class _FixtureServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        # A hedge loser is cancelled mid-write; its BrokenPipe is expected.
        pass


def _site_context():
    site = _Site()
    server = _FixtureServer(("127.0.0.1", 0), _handler(site))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    return site, server, thread, base


def _stop(server, thread) -> None:
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


def _urls(base: str) -> list[str]:
    return [f"{base}/page{i}" for i in range(PAGES)]


def test_frontier_identity_battery_matches_the_sequential_shape():
    site, server, thread, base = _site_context()
    try:
        results = asyncio.run(
            crawl_frontier(
                base + "/",
                max_urls=PAGES,
                allow_local_fixture=True,
                cache_mode="bypass",
            )
        )
        fetched = set(site.page_paths)
    finally:
        _stop(server, thread)

    expected_urls = _urls(base)
    assert [result.url for result in results] == expected_urls, (
        "concurrent rows must come back in request order"
    )
    assert fetched == {f"/page{i}" for i in range(PAGES)}, fetched
    assert all(result.status == "ok" for result in results)
    assert all(result.fields["title"] == "Frontier Identity Page" for result in results)
    texts = {result.fields["text"] for result in results}
    assert texts == {
        "Identity fixture article. This paragraph is long enough to survive "
        "extraction and short enough that no row reaches for a browser render, "
        "so every row in the battery compares byte for byte."
    }
    assert all(result.fields["sub_pages"] == expected_urls for result in results)


def test_frontier_rows_overlap_while_starts_stay_paced():
    site, server, thread, base = _site_context()
    try:
        discovery = SitemapDiscoveryPort(max_urls=PAGES, respect_robots=True)
        urls = asyncio.run(asyncio.to_thread(discovery.urls, base + "/"))
        urls = [url for url in urls if discovery.allowed(url)][:PAGES]
        site.reset()
        requests = [
            CrawlRequest(
                schema_version=1,
                url=url,
                request_id=f"pace-{i}",
                deadline_s=45,
                cache_mode="bypass",
                allow_local_fixture=True,
            )
            for i, url in enumerate(urls)
        ]
        started = time.perf_counter()
        results = asyncio.run(crawl_many(requests, shared_limiters={}))
        makespan = time.perf_counter() - started
        # Logical pacing: the first arrival of each path is the paced request.
        # Later arrivals of the same path are hedge duplicates, which are
        # load, not starts.
        first_by_path: dict[str, float] = {}
        server_requests = 0
        for path, stamp in site.starts:
            if not path.startswith("/page"):
                continue
            server_requests += 1
            first_by_path.setdefault(path, stamp)
        page_starts = sorted(first_by_path.values())
        max_inflight = site.max_inflight
    finally:
        _stop(server, thread)

    gaps = [later - earlier for earlier, later in zip(page_starts, page_starts[1:])]
    assert all(result.status == "ok" for result in results)
    assert max_inflight >= 2, "rows must actually overlap; the fetch path is concurrent now"
    assert min(gaps) >= 0.09, f"host bucket burst: start gaps were {gaps}"
    # Every page here is slower than the hedge delay, so this fixture is the
    # hedge's worst case: one duplicate per page, never more.
    assert server_requests <= 2 * PAGES, (
        f"hedge load must stay bounded: {server_requests} server requests "
        f"for {PAGES} logical pages"
    )
    # 8 rows x 0.25s sequential would be 2.0s; a paced, overlapping crawl
    # starts every 0.125s and finishes the last row around 1.1s.
    assert makespan < 1.7, f"concurrent frontier took {makespan:.2f}s"
