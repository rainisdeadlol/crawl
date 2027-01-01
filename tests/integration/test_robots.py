"""Robots.txt access policy, crawl-delay and discovery document bounds."""

from __future__ import annotations

import asyncio
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import cast

import pytest

from crawl.adapters.discovery import SitemapDiscoveryPort
from crawl.api import crawl_frontier

PAGE = b"<html><body><p>robots fixture</p></body></html>"
NS = "http://www.sitemaps.org/schemas/sitemap/0.9"


def _urlset(locs: list[str]) -> bytes:
    body = "".join(f"<url><loc>{loc}</loc></url>" for loc in locs)
    return (
        f'<?xml version="1.0" encoding="UTF-8"?>'
        f'<urlset xmlns="{NS}">{body}</urlset>'
    ).encode()


def _index(locs: list[str]) -> bytes:
    body = "".join(f"<sitemap><loc>{loc}</loc></sitemap>" for loc in locs)
    return (
        f'<?xml version="1.0" encoding="UTF-8"?>'
        f'<sitemapindex xmlns="{NS}">{body}</sitemapindex>'
    ).encode()


class _Httpd(ThreadingHTTPServer):
    routes: dict[str, tuple[str, bytes]]
    hits: list[tuple[str, float]]


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        httpd = cast("_Httpd", self.server)
        httpd.hits.append((self.path, time.monotonic()))
        route = httpd.routes.get(self.path)
        if route is None:
            self.send_error(404)
            return
        ctype, body = route
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


class RobotsSite:
    def __init__(self, routes: dict[str, tuple[str, bytes]]):
        self.httpd = _Httpd(("127.0.0.1", 0), _Handler)
        self.httpd.routes = routes
        self.httpd.hits = []
        self.port = self.httpd.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self._thread.start()

    def url(self, path: str) -> str:
        return self.base + path

    @property
    def hits(self) -> list[tuple[str, float]]:
        return self.httpd.hits

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self._thread.join(timeout=5)


ROBOTS = "User-agent: *\nDisallow: /private\nAllow: /private/public\n"


@pytest.fixture
def site():
    s = RobotsSite(
        {
            "/": ("text/html", PAGE),
            "/robots.txt": ("text/plain", ROBOTS.encode()),
        }
    )
    # Sitemap URLs need the bound server URL, so they are added after bind.
    s.httpd.routes["/sitemap.xml"] = (
        "application/xml",
        _urlset([s.url("/ok"), s.url("/private/secret"), s.url("/private/public")]),
    )
    for path in ("/ok", "/private/secret", "/private/public"):
        s.httpd.routes[path] = ("text/html", PAGE)
    yield s
    s.close()


@pytest.fixture
def delay_site():
    s = RobotsSite({})
    s.httpd.routes["/robots.txt"] = (
        "text/plain",
        (
            "User-agent: *\n"
            "Crawl-delay: 1\n"
            f"Sitemap: {s.url('/sitemap.xml')}\n"
        ).encode(),
    )
    s.httpd.routes["/sitemap.xml"] = (
        "application/xml",
        _urlset([s.url("/page")]),
    )
    s.httpd.routes["/page"] = ("text/html", PAGE)
    yield s
    s.close()


def test_allowed_blocks_disallow_and_allow_re_allows(site):
    port = SitemapDiscoveryPort()
    assert port.allowed(site.url("/ok")) is True
    assert port.allowed(site.url("/private/secret")) is False
    assert port.allowed(site.url("/private/public")) is True
    assert SitemapDiscoveryPort(respect_robots=False).allowed(
        site.url("/private/secret")
    ) is True


def test_frontier_filters_disallowed_urls(site):
    results = asyncio.run(
        crawl_frontier(
            site.url("/sitemap.xml"),
            max_urls=10,
            allow_local_fixture=True,
            cache_mode="bypass",
        )
    )
    urls = {r.url for r in results}
    assert site.url("/ok") in urls
    assert site.url("/private/public") in urls
    assert site.url("/private/secret") not in urls
    # The crawl, not just the result list, must skip the disallowed page.
    fetched = [path for path, _ in site.hits]
    assert "/private/secret" not in fetched
    assert "/ok" in fetched
    assert "/private/public" in fetched


def test_frontier_opt_out_crawls_disallowed_urls(site):
    results = asyncio.run(
        crawl_frontier(
            site.url("/sitemap.xml"),
            max_urls=10,
            respect_robots=False,
            allow_local_fixture=True,
            cache_mode="bypass",
        )
    )
    urls = {r.url for r in results}
    assert {site.url("/ok"), site.url("/private/secret"), site.url("/private/public")} <= urls
    fetched = [path for path, _ in site.hits]
    assert "/private/secret" in fetched


def test_frontier_blocks_disallowed_seed():
    # No sitemap: discovery falls back to the seed, which robots forbids.
    # The crawl must then return nothing rather than fetch the seed page.
    probe = RobotsSite({})
    probe.httpd.routes["/lonely"] = ("text/html", PAGE)
    probe.httpd.routes["/robots.txt"] = (
        "text/plain",
        b"User-agent: *\nDisallow: /\n",
    )
    try:
        results = asyncio.run(
            crawl_frontier(
                probe.url("/lonely"),
                allow_local_fixture=True,
                cache_mode="bypass",
            )
        )
        assert results == []
        assert [p for p, _ in probe.hits].count("/lonely") == 1
    finally:
        probe.close()


def test_frontier_passes_derived_max_docs(site, monkeypatch):
    captured: dict = {}

    class Spy:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        def urls(self, seed: str) -> list[str]:
            return []

        def allowed(self, url: str) -> bool:
            return True

    monkeypatch.setattr("crawl.api.SitemapDiscoveryPort", Spy)
    asyncio.run(
        crawl_frontier(
            site.url("/sitemap.xml"),
            max_urls=7,
            allow_local_fixture=True,
            cache_mode="bypass",
        )
    )
    assert captured["max_docs"] == max(16, 4 * 7 + 8)


def test_frontier_document_fetches_bound_by_max_docs():
    # 500 index children, each an empty sitemap: discovery never fills its
    # page list, so only the document bound can stop it.
    max_urls = 3
    max_docs = max(16, 4 * max_urls + 8)
    probe = RobotsSite({})
    probe.httpd.routes["/"] = ("text/html", PAGE)
    probe.httpd.routes["/robots.txt"] = ("text/plain", ROBOTS.encode())
    children = [probe.url(f"/s{i}.xml") for i in range(500)]
    probe.httpd.routes["/sitemap.xml"] = ("application/xml", _index(children))
    for i in range(500):
        probe.httpd.routes[f"/s{i}.xml"] = ("application/xml", _urlset([]))
    try:
        asyncio.run(
            crawl_frontier(
                probe.url("/"),
                max_urls=max_urls,
                allow_local_fixture=True,
                cache_mode="bypass",
            )
        )
        child_fetches = [
            path
            for path, _ in probe.hits
            if re.fullmatch(r"/s\d+\.xml", path)
        ]
        assert len(child_fetches) <= max_docs
        assert len(child_fetches) < 500
    finally:
        probe.close()


def test_crawl_delay_gaps_discovery_requests(delay_site):
    urls = SitemapDiscoveryPort().urls(delay_site.url("/robots.txt"))
    assert urls == [delay_site.url("/page")]
    at = {path: stamp for path, stamp in delay_site.hits}
    # Robots seed and its sitemap fetch must be at least a second apart.
    assert at["/sitemap.xml"] - at["/robots.txt"] >= 0.9
