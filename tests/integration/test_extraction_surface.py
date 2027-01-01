"""Links/images/iframes/citations derive from the parsed DOM.

All four fields come from the already-parsed lxml tree, are bounded, and are
always present as JSON-serializable lists, including on empty or malformed
bodies.
"""
import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import pytest

from crawl import crawl
from crawl.adapters.extract import TrafilaturaExtractPort
from crawl.ports import ExtractRecord
from crawl.schema import CrawlRequest

PORT = TrafilaturaExtractPort()
URL = "https://news.example.test/story/2026/11/21/guide"

PAGE = """<!doctype html><html lang="en"><head>
<title>Field Guide to Web Extraction</title>
<meta name="description" content="How extraction surfaces are built.">
</head><body>
<article>
<h1 id="intro">Field Guide to Web Extraction</h1>
<p>Long body text with enough ordinary words about crawling and extraction
quality to look like a real article body for this fixture page here today.</p>
<nav>
  <a href="/about">About us</a>
  <a href="/about">About us again</a>
  <a href="//partner.example.org/coop">Partner</a>
  <a href="mailto:letters@news.example.test">Write</a>
  <a href="javascript:void(0)">Share</a>
  <a href="#methods">Jump to methods</a>
  <a href="https://outside.test/references">References</a>
</nav>
<h2 id="methods">Methods</h2>
<p>More body text with enough ordinary words about crawling and extraction
quality to keep the article body realistic, plus a
<a href="https://outside.test/references">References (repeat)</a> link.</p>
<picture>
  <source srcset="https://media.example.test/hero-480.webp 480w, https://media.example.test/hero-960.webp 960w">
  <img src="/img/hero.jpg" alt="Hero">
</picture>
<img src="data:image/gif;base64,R0lGODlhAQABAAAAACw=" alt="tracking pixel">
<img src="https://media.example.test/logo.png" alt="Logo">
<iframe src="https://www.youtube.com/embed/abc123" title="Video"></iframe>
<iframe src="javascript:void(0)"></iframe>
</article>
</body></html>"""


def _extract(html: str, url: str = URL) -> ExtractRecord:
    return PORT.extract(html.encode(), url)


def test_links_surface():
    record = _extract(PAGE)
    # Iframe targets join the link surface (embed URL plus its watch form).
    assert record.fields["links"] == [
        "https://news.example.test/about",
        "https://partner.example.org/coop",
        "https://outside.test/references",
        "https://www.youtube.com/embed/abc123",
        "https://www.youtube.com/watch?v=abc123",
    ]


def test_images_surface():
    record = _extract(PAGE)
    assert record.fields["images"] == [
        "https://media.example.test/hero-480.webp",
        "https://news.example.test/img/hero.jpg",
        "https://media.example.test/logo.png",
    ]


def test_iframes_surface():
    record = _extract(PAGE)
    assert record.fields["iframes"] == ["https://www.youtube.com/embed/abc123"]


def test_citations_surface():
    record = _extract(PAGE)
    assert record.fields["citations"] == [
        {"text": "Partner", "href": "https://partner.example.org/coop"},
        {"text": "Jump to methods", "href": "#methods"},
        {"text": "References", "href": "https://outside.test/references"},
        {"text": "References (repeat)", "href": "https://outside.test/references"},
    ]


def test_surface_caps_and_json_serializable():
    links = "".join(f'<a href="/p/{i}">P{i}</a>' for i in range(505))
    images = "".join(f'<img src="https://img.example.test/{i}.jpg">' for i in range(205))
    frames = "".join(f'<iframe src="https://frame.example.test/{i}"></iframe>' for i in range(25))
    cites = "".join(f'<a href="https://cite.example.test/{i}">C{i}</a>' for i in range(102))
    record = _extract(f"<html><body>{links}{images}{frames}{cites}</body></html>")
    assert len(record.fields["links"]) == 500
    assert len(record.fields["images"]) == 200
    assert len(record.fields["iframes"]) == 20
    assert len(record.fields["citations"]) == 100
    surface = {key: record.fields[key] for key in ("links", "images", "iframes", "citations")}
    json.dumps(surface)


def test_malformed_html_yields_empty_lists():
    for body in (b"", b"<", b"\x00\x01\x02garbage\x03", b"<html><body><p"):
        record = PORT.extract(body, URL)
        for key in ("links", "images", "iframes", "citations"):
            assert record.fields[key] == []


def test_surface_survives_trafilatura_failure(monkeypatch):
    import trafilatura

    def boom(*args, **kwargs):
        raise RuntimeError("trafilatura unavailable")

    monkeypatch.setattr(trafilatura, "extract", boom)
    record = _extract(PAGE)
    assert record.fields["links"]
    assert record.fields["images"]
    assert record.fields["iframes"]
    assert record.fields["citations"]


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        page = PAGE.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(page)))
        self.end_headers()
        self.wfile.write(page)

    def log_message(self, format, *args):
        pass


@pytest.fixture
def surface_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/story"
    server.shutdown()
    server.server_close()


def test_public_crawl_surfaces_all_four_fields(surface_server):
    """The documented entry point must carry the surface into result.fields."""
    request = CrawlRequest(
        schema_version=1,
        url=surface_server,
        request_id="surface-public-1",
        cache_mode="bypass",
        allow_local_fixture=True,
    )
    result = asyncio.run(crawl(request))
    assert result.status == "ok", result.errors
    parts = urlsplit(surface_server)
    base = f"{parts.scheme}://{parts.hostname}:{parts.port}"
    # Protocol-relative hrefs inherit the page scheme: the fixture is http.
    partner = f"{parts.scheme}://partner.example.org/coop"
    assert result.fields["links"] == [
        f"{base}/about",
        partner,
        "https://outside.test/references",
        "https://www.youtube.com/embed/abc123",
        "https://www.youtube.com/watch?v=abc123",
    ]
    assert result.fields["images"] == [
        "https://media.example.test/hero-480.webp",
        f"{base}/img/hero.jpg",
        "https://media.example.test/logo.png",
    ]
    assert result.fields["iframes"] == ["https://www.youtube.com/embed/abc123"]
    assert result.fields["citations"] == [
        {"text": "Partner", "href": partner},
        {"text": "Jump to methods", "href": "#methods"},
        {"text": "References", "href": "https://outside.test/references"},
        {"text": "References (repeat)", "href": "https://outside.test/references"},
    ]
