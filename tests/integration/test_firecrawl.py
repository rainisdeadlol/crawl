"""Firecrawl free self-hosted port, exercised against a local fake dock."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from crawl.adapters.firecrawl import FirecrawlPort
from crawl.ports import PortError

MARKDOWN = (
    "# Pour-over coffee\n\n"
    "Steps in the [brewing guide](https://page.test/guide) and the "
    "![cover](https://page.test/cover.jpg)."
)
SCRAPE_LINKS = ["https://page.test/guide", "https://page.test/beans"]
MAP_LINKS = ["https://page.test/", "https://page.test/guide", "https://page.test/about"]

_SEEN: list[tuple[str, dict[str, str], dict]] = []


class _FakeDock(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", 0))
        payload = json.loads(self.rfile.read(length))
        _SEEN.append((self.path, dict(self.headers), payload))
        if self.path == "/v2/scrape":
            target = str(payload.get("url") or "")
            if target.endswith("/error"):
                reply = {"success": False, "error": "target blocked"}
            elif target.endswith("/nodata"):
                reply = {"success": True}
            else:
                page = {
                    "markdown": MARKDOWN,
                    "metadata": {
                        "title": "Pour-over coffee",
                        "statusCode": 200,
                        "contentType": "text/html; charset=utf-8",
                        "sourceURL": "https://page.test/guide",
                        "ogDescription": "A short guide",
                        "og:image": "https://page.test/cover.jpg",
                    },
                }
                if not target.endswith("/no-links"):
                    page["links"] = SCRAPE_LINKS
                reply = {"success": True, "data": page}
        elif self.path == "/v2/map":
            reply = {"links": MAP_LINKS}
        else:
            self.send_response(404)
            self.end_headers()
            return
        raw = json.dumps(reply).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def fake_dock():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeDock)
    _SEEN.clear()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", _SEEN
    finally:
        server.shutdown()
        server.server_close()


def test_scrape_returns_markdown_title_and_links(fake_dock, monkeypatch):
    monkeypatch.delenv("CRAWL_FIRECRAWL_API_KEY", raising=False)
    base_url, seen = fake_dock

    record = FirecrawlPort(base_url=base_url).scrape("https://page.test/guide")

    assert record.markdown == MARKDOWN
    assert record.text == MARKDOWN
    assert record.title == "Pour-over coffee"
    assert record.fields["links"] == SCRAPE_LINKS
    assert record.fields["status_code"] == 200
    assert record.fields["final_url"] == "https://page.test/guide"
    assert record.fields["content_type"] == "text/html"
    assert record.fields["og"]["og:description"] == "A short guide"
    assert record.fields["og"]["og:image"] == "https://page.test/cover.jpg"

    path, headers, payload = seen[0]
    assert path == "/v2/scrape"
    assert payload == {"url": "https://page.test/guide", "formats": ["markdown"]}
    sent = {key.lower(): value for key, value in headers.items()}
    assert sent["content-type"] == "application/json"
    assert "authorization" not in sent


def test_map_returns_urls(fake_dock):
    base_url, seen = fake_dock

    assert FirecrawlPort(base_url=base_url).map("https://page.test") == MAP_LINKS

    path, _headers, payload = seen[0]
    assert path == "/v2/map"
    assert payload == {"url": "https://page.test"}


def test_local_target_refused_without_flag(fake_dock):
    base_url, seen = fake_dock

    with pytest.raises(PortError, match="public"):
        FirecrawlPort(base_url=base_url).scrape("http://127.0.0.1/private")

    assert seen == []


def test_map_refuses_local_target(fake_dock):
    base_url, seen = fake_dock

    with pytest.raises(PortError, match="public"):
        FirecrawlPort(base_url=base_url).map("http://localhost/admin")

    assert seen == []


def test_local_target_allowed_with_fixture_flag(fake_dock):
    base_url, seen = fake_dock
    port = FirecrawlPort(base_url=base_url, allow_local_fixture=True)

    record = port.scrape("http://127.0.0.1/page")

    assert record.markdown == MARKDOWN
    assert seen[0][2]["url"] == "http://127.0.0.1/page"


def test_default_base_url_when_env_unset(monkeypatch):
    monkeypatch.delenv("CRAWL_FIRECRAWL_URL", raising=False)

    assert FirecrawlPort().base_url == "http://localhost:3002"


def test_base_url_from_env(monkeypatch):
    monkeypatch.setenv("CRAWL_FIRECRAWL_URL", "http://127.0.0.1:3999/")

    assert FirecrawlPort().base_url == "http://127.0.0.1:3999/"


def test_scrape_lifts_markdown_links_when_dock_omits_them(fake_dock):
    base_url, _seen = fake_dock

    record = FirecrawlPort(base_url=base_url).scrape("https://page.test/no-links")

    # The image is markdown, not a link; only the anchor survives.
    assert record.fields["links"] == ["https://page.test/guide"]


def test_scrape_rejects_oversized_response(fake_dock):
    base_url, _seen = fake_dock

    with pytest.raises(PortError, match="exceeds"):
        FirecrawlPort(base_url=base_url, max_bytes=10).scrape("https://page.test/guide")


def test_scrape_rejects_dock_error_payload(fake_dock):
    base_url, _seen = fake_dock

    with pytest.raises(PortError, match="rejected"):
        FirecrawlPort(base_url=base_url).scrape("https://page.test/error")


def test_scrape_requires_data_object(fake_dock):
    base_url, _seen = fake_dock

    with pytest.raises(PortError, match="no data"):
        FirecrawlPort(base_url=base_url).scrape("https://page.test/nodata")


def test_non_http_target_refused(fake_dock):
    base_url, seen = fake_dock

    with pytest.raises(PortError, match="http"):
        FirecrawlPort(base_url=base_url).scrape("file:///etc/passwd")

    assert seen == []
