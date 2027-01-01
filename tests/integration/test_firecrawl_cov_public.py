"""Public crawl() wiring for the Firecrawl fallback lane.

The pipeline only consults Firecrawl when CRAWL_FIRECRAWL=1, so helper-level
port tests cannot reach the adoption or the best-effort fallback here.
"""
from __future__ import annotations

import asyncio
import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from crawl.api import crawl
from crawl.schema import CrawlRequest

STATIC_PAGE = (
    b"<html><head><title>Static shell</title></head><body>"
    b'<p>This static page has a little text and one link to keep.</p>'
    b'<a href="#top">top</a>'
    b'<a href="https://site.test/static-link">static link</a>'
    b'<img src="https://site.test/logo.png">'
    b"</body></html>"
)
STATIC_LEAD = "This static page has a little text and one link to keep."
DOCK_TITLE = "Dock title"
DOCK_MARKDOWN = "# Dock title\n\n" + ("The dock recovered this longer body from the page. " * 12)

_DOCK_SEEN: list[tuple[str, dict]] = []


class _StaticPage(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(STATIC_PAGE)))
        self.end_headers()
        self.wfile.write(STATIC_PAGE)

    def log_message(self, format: str, *args: object) -> None:
        pass


class _FirecrawlDock(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", 0))
        payload = json.loads(self.rfile.read(length))
        _DOCK_SEEN.append((self.path, payload))
        page = {
            "markdown": DOCK_MARKDOWN,
            "metadata": {
                "title": DOCK_TITLE,
                "statusCode": 200,
                "contentType": "text/markdown; charset=utf-8",
                "sourceURL": str(payload.get("url") or ""),
            },
        }
        raw = json.dumps({"success": True, "data": page}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def static_origin():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _StaticPage)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def firecrawl_dock():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FirecrawlDock)
    _DOCK_SEEN.clear()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", _DOCK_SEEN
    finally:
        server.shutdown()
        server.server_close()


def test_public_crawl_adopts_the_firecrawl_body(
    static_origin, firecrawl_dock, monkeypatch
) -> None:
    dock_base, seen = firecrawl_dock
    page_url = f"{static_origin}/page"
    monkeypatch.delenv("CRAWL_FIRECRAWL_API_KEY", raising=False)
    monkeypatch.setenv("CRAWL_FIRECRAWL", "1")
    monkeypatch.setenv("CRAWL_FIRECRAWL_URL", dock_base)

    result = asyncio.run(
        crawl(
            CrawlRequest(
                schema_version=1,
                url=page_url,
                request_id="fc-pub-adopt",
                allow_local_fixture=True,
                cache_mode="bypass",
                deadline_s=10.0,
            )
        )
    )

    assert result.status == "ok"
    assert result.fields["title"] == DOCK_TITLE
    assert result.fields["text"] == DOCK_MARKDOWN
    assert result.fields["markdown"] == DOCK_MARKDOWN
    assert result.fields["http_status"] == 200
    # Fields the dock does not carry are merged in from the static pass.
    assert result.fields["images"] == ["https://site.test/logo.png"]
    assert result.fields["citations"] == [
        {"text": "top", "href": "#top"},
        {"text": "static link", "href": "https://site.test/static-link"},
    ]
    assert len(seen) == 1
    path, payload = seen[0]
    assert path == "/v2/scrape"
    assert payload["url"] == page_url
    assert payload["formats"] == ["markdown"]


def test_public_crawl_keeps_the_static_body_when_the_dock_is_down(
    static_origin, monkeypatch
) -> None:
    # Bound but never listening: the dock address is reserved and refuses connects.
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        dead_base = f"http://127.0.0.1:{reserved.getsockname()[1]}"
        monkeypatch.setenv("CRAWL_FIRECRAWL", "1")
        monkeypatch.setenv("CRAWL_FIRECRAWL_URL", dead_base)
        result = asyncio.run(
            crawl(
                CrawlRequest(
                    schema_version=1,
                    url=f"{static_origin}/page",
                    request_id="fc-pub-dead",
                    allow_local_fixture=True,
                    cache_mode="bypass",
                    deadline_s=10.0,
                )
            )
        )

    assert result.status == "ok"
    assert result.fields["title"] == "Static shell"
    assert STATIC_LEAD in result.fields["text"]
    assert result.fields["http_status"] == 200
    assert result.fields["images"] == ["https://site.test/logo.png"]
