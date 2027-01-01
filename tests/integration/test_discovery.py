"""L16 discovery: local sitemap/RSS/Atom fixtures, bounded frontier, dedupe."""

import gzip
import html
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import cast

import pytest

from crawl._internal.url import dedupe, normalize
from crawl.adapters.discovery import MAX_DOCS, MAX_URLS, SitemapDiscoveryPort

NS = "http://www.sitemaps.org/schemas/sitemap/0.9"


def _urlset(locs):
    body = "".join(f"<url><loc>{html.escape(loc)}</loc></url>" for loc in locs)
    return f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="{NS}">{body}</urlset>'


def _index(locs):
    body = "".join(f"<sitemap><loc>{html.escape(loc)}</loc></sitemap>" for loc in locs)
    return (
        f'<?xml version="1.0" encoding="UTF-8"?>'
        f'<sitemapindex xmlns="{NS}">{body}</sitemapindex>'
    )


def _rss(items):
    # USP drops an <item> with no <title> and no <description>.
    body = "".join(
        f"<item><title>{html.escape(title)}</title><link>{html.escape(link)}</link></item>"
        for link, title in items
    )
    return (
        '<?xml version="1.0"?><rss version="2.0">'
        f"<channel><title>Fixture</title>{body}</channel></rss>"
    )


def _atom(entries):
    # USP drops an <entry> with no <title> and no <summary>.
    body = "".join(
        f'<entry><title>{html.escape(title)}</title>'
        f'<link href="{html.escape(href)}" rel="alternate"/></entry>'
        for href, title in entries
    )
    return (
        '<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">'
        f"<title>Fixture</title>{body}</feed>"
    )


class _Httpd(ThreadingHTTPServer):
    routes: dict[str, tuple[str, bytes]]
    requests: list[str]


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        httpd = cast("_Httpd", self.server)
        httpd.requests.append(self.path)
        route = httpd.routes.get(self.path)
        if route is None:
            self.send_response(404)
            self.end_headers()
            return
        ctype, body = route
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


class FixtureServer:
    def __init__(self):
        self.routes = {}
        self.requests = []
        self._httpd = _Httpd(("127.0.0.1", 0), _Handler)
        self._httpd.routes = self.routes
        self._httpd.requests = self.requests
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    @property
    def port(self):
        return self._httpd.server_address[1]

    def url(self, path):
        return f"http://127.0.0.1:{self.port}{path}"

    def add(self, path, body, ctype="application/xml"):
        if isinstance(body, str):
            body = body.encode()
        self.routes[path] = (ctype, body)

    def close(self):
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=5)


@pytest.fixture
def discovery_server():
    server = FixtureServer()
    yield server
    server.close()


def test_normalize_drops_fragment_case_and_default_port():
    assert normalize(" HTTPS://Example.COM:443/a/b#frag ") == "https://example.com/a/b"
    assert normalize("http://example.com") == "http://example.com/"
    assert normalize("mailto:a@b.test") == ""
    assert normalize("http:///nohost") == ""


def test_dedupe_keeps_first_normalized_form():
    urls = [
        "https://example.com/a",
        "https://EXAMPLE.com/a#section",
        "http://example.com/",
        "http://example.com",
    ]
    assert dedupe(urls) == ["https://example.com/a", "http://example.com/"]


def test_sitemap_urls_are_normalized_and_deduped(discovery_server):
    discovery_server.add(
        "/sitemap.xml",
        _urlset(
            [
                "http://Example.com/p1",
                "http://example.com/p1#section",
                "http://example.com/p2?b=2&a=1",
            ]
        ),
    )
    urls = SitemapDiscoveryPort().urls(discovery_server.url("/sitemap.xml"))
    assert urls == ["http://example.com/p1", "http://example.com/p2?b=2&a=1"]


def test_rss_and_atom_feeds_yield_links(discovery_server):
    discovery_server.add(
        "/rss.xml",
        _rss([("http://example.com/r1", "One"), ("http://example.com/r2", "Two")]),
        "application/rss+xml",
    )
    discovery_server.add(
        "/atom.xml",
        _atom([("http://example.com/a1", "Alpha"), ("http://example.com/a2", "Beta")]),
        "application/atom+xml",
    )
    port = SitemapDiscoveryPort()
    assert port.urls(discovery_server.url("/rss.xml")) == [
        "http://example.com/r1",
        "http://example.com/r2",
    ]
    assert port.urls(discovery_server.url("/atom.xml")) == [
        "http://example.com/a1",
        "http://example.com/a2",
    ]


def test_llms_txt_yields_markdown_links(discovery_server):
    # Discovery rung: docs hubs publish their URL set as markdown bullets.
    # llms.txt stays inside the seed origin like every other discovery lane,
    # so a hostile llms.txt cannot point the crawler at private addresses.
    same = discovery_server.url("/a1")
    discovery_server.add(
        "/llms.txt",
        "# Docs\n\n"
        f"- [Alpha]({same})\n"
        "- [Beta](/b2)\n"
        "- [Evil](http://example.com/evil)\n"
        "- [No](./relative)\n- [Jump](#anchor)\n",
        "text/plain",
    )
    urls = SitemapDiscoveryPort().urls(discovery_server.url("/llms.txt"))
    assert same in urls
    assert any(u.endswith("/b2") for u in urls)
    assert not any("example.com" in u for u in urls)
    assert not any(u.startswith("#") for u in urls)
    assert len(urls) == 2


def test_sitemap_index_fetches_each_child_once(discovery_server):
    discovery_server.add(
        "/sitemap.xml",
        _index(
            [
                discovery_server.url("/a.xml"),
                discovery_server.url("/b.xml"),
                discovery_server.url("/a.xml"),
            ]
        ),
    )
    discovery_server.add("/a.xml", _urlset(["http://example.com/a1"]))
    # /b.xml is deliberately absent: one dead child must not sink the crawl.
    urls = SitemapDiscoveryPort().urls(discovery_server.url("/sitemap.xml"))
    assert urls == ["http://example.com/a1"]
    assert discovery_server.requests.count("/a.xml") == 1


def test_homepage_seed_falls_back_to_origin_sitemap(discovery_server):
    discovery_server.add("/sitemap.xml", _urlset(["http://example.com/h1"]))
    urls = SitemapDiscoveryPort().urls(discovery_server.url("/"))
    assert urls == ["http://example.com/h1"]


def test_robots_txt_sitemap_lines_lead_to_feeds(discovery_server):
    discovery_server.add("/robots.txt", "User-agent: *\nSitemap: /feed.xml\n", "text/plain")
    discovery_server.add("/feed.xml", _rss([("http://example.com/f1", "Feed item")]))
    urls = SitemapDiscoveryPort().urls(discovery_server.url("/"))
    assert urls == ["http://example.com/f1"]


def test_page_list_stops_at_max_urls(discovery_server):
    discovery_server.add(
        "/sitemap.xml", _urlset([f"http://example.com/p{i}" for i in range(500)])
    )
    assert SitemapDiscoveryPort(max_urls=25).urls(discovery_server.url("/sitemap.xml")) == [
        f"http://example.com/p{i}" for i in range(25)
    ]
    assert MAX_URLS == 100_000


def test_document_frontier_is_bounded(discovery_server):
    children = [discovery_server.url(f"/s{i}.xml") for i in range(50)]
    discovery_server.add("/sitemap.xml", _index(children))
    for i in range(50):
        discovery_server.add(f"/s{i}.xml", _urlset([f"http://example.com/p{i}"]))
    urls = SitemapDiscoveryPort(max_urls=3, max_docs=4).urls(discovery_server.url("/sitemap.xml"))
    assert len(urls) == 3
    # the index plus at most three children, never one fetch per index entry
    assert len(discovery_server.requests) == 4
    assert MAX_DOCS == 100_000


def test_cross_origin_sitemap_children_are_not_fetched(discovery_server):
    # A second server on another port: if the origin check were missing,
    # /b.xml would be fetched and b1 would show up in the result.
    other = FixtureServer()
    try:
        other.add("/b.xml", _urlset(["http://example.com/b1"]))
        discovery_server.add(
            "/sitemap.xml",
            _index([discovery_server.url("/a.xml"), other.url("/b.xml")]),
        )
        discovery_server.add("/a.xml", _urlset(["http://example.com/a1"]))
        urls = SitemapDiscoveryPort().urls(discovery_server.url("/sitemap.xml"))
        assert urls == ["http://example.com/a1"]
        assert "/b.xml" not in other.requests
    finally:
        other.close()


def test_gzipped_sitemap_is_decompressed(discovery_server):
    body = gzip.compress(_urlset(["http://example.com/g1"]).encode())
    discovery_server.add("/sitemap.xml.gz", body, "application/gzip")
    urls = SitemapDiscoveryPort().urls(discovery_server.url("/sitemap.xml.gz"))
    assert urls == ["http://example.com/g1"]


def test_oversized_document_is_skipped(discovery_server):
    discovery_server.add("/sitemap.xml", _urlset(["http://example.com/too-big"]))
    urls = SitemapDiscoveryPort(max_doc_bytes=10).urls(discovery_server.url("/sitemap.xml"))
    assert urls == []
