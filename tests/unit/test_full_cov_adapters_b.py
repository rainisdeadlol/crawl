"""Coverage lane B: extract, firecrawl and api boundary behavior.

Every test here pins a behavior a caller can observe: a port refusing bad
input, a recovery rule producing different text, or a public batch contract.
"""
from __future__ import annotations

import asyncio
import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from crawl.adapters.extract import TrafilaturaExtractPort
from crawl.adapters.firecrawl import FirecrawlPort
from crawl.api import _crawl_one, crawl_frontier, crawl_many
from crawl.ports import PortError
from crawl.schema import CrawlRequest, CrawlResult

ROUTE_TEXT = "Welcome to the dashboard overview page"
SPA_HTML = (
    "<html><head><title></title></head><body>"
    "<astro-island props='" + json.dumps({"headline": ROUTE_TEXT}) + "'>"
    "</astro-island></body></html>"
)
# A document with no element root: lxml refuses it, so both surfaces stay empty.
NO_ROOT_HTML = "<!--" + "filler " * 8 + "-->"


def test_extract_rejects_a_binary_document_body() -> None:
    with pytest.raises(PortError, match="binary document body is not HTML"):
        TrafilaturaExtractPort().extract(b"%PDF-1.7\n1 0 obj", "https://page.test/doc.pdf")


def test_extract_fills_an_empty_spa_shell_from_route_data() -> None:
    record = TrafilaturaExtractPort().extract(SPA_HTML.encode(), "https://page.test/app")

    assert record.text == ROUTE_TEXT
    assert record.markdown == ROUTE_TEXT


def test_extract_returns_empty_surfaces_for_a_body_with_no_root_element() -> None:
    record = TrafilaturaExtractPort().extract(NO_ROOT_HTML.encode(), "https://page.test/")

    assert record.title == ""
    assert record.text == ""
    assert record.fields["links"] == []
    assert record.fields["images"] == []
    assert record.fields["citations"] == []


def test_extract_drops_an_unparseable_href() -> None:
    page = (
        b"<html><body>"
        b'<a href="http://[bad">broken</a>'
        b'<a href="/ok">ok</a>'
        b'<a href="#jump">jump</a>'
        b"</body></html>"
    )

    record = TrafilaturaExtractPort().extract(page, "https://page.test/")

    assert record.fields["links"] == ["https://page.test/ok"]
    assert record.fields["citations"] == [{"text": "jump", "href": "#jump"}]


def test_extract_keeps_fragment_citations_when_the_page_url_is_malformed() -> None:
    page = b'<html><body><a href="#sec">Jump</a></body></html>'

    record = TrafilaturaExtractPort().extract(page, "http://[bad")

    assert record.fields["links"] == []
    assert record.fields["citations"] == [{"text": "Jump", "href": "#sec"}]


def test_extract_skips_an_empty_srcset() -> None:
    page = (
        b"<html><body>"
        b"<source srcset=''>"
        b'<source srcset="https://page.test/a.jpg 1x">'
        b'<img src="https://page.test/b.png">'
        b"</body></html>"
    )

    record = TrafilaturaExtractPort().extract(page, "https://page.test/")

    assert record.fields["images"] == [
        "https://page.test/a.jpg",
        "https://page.test/b.png",
    ]


_SEEN: list[tuple[str, dict]] = []


def _reply_for(target: str) -> tuple[bytes, str]:
    if target.endswith("/plain"):
        return b"<!doctype html><p>the dock answered html", "text/html"
    if target.endswith("/list"):
        return b"[]", "application/json"
    if target.endswith("/weird-status"):
        page = {"markdown": "Dock body", "metadata": {"statusCode": "N/A", "title": "T"}}
    elif target.endswith("/no-url-links"):
        page = {
            "markdown": (
                "[rel](guide) [mail](mailto:a@b.test) [frag](#top) "
                "[path](/p) ![img](https://page.test/i.png)"
            ),
            "metadata": {"title": "Links"},
        }
    elif target.endswith("/many-links"):
        page = {
            "markdown": " ".join(
                f"[link{i}](https://page.test/l{i})" for i in range(350)
            ),
            "metadata": {"title": "Many"},
        }
    else:
        raise AssertionError(f"no fake reply for {target}")
    return json.dumps({"success": True, "data": page}).encode(), "application/json"


class _Dock(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", 0))
        payload = json.loads(self.rfile.read(length))
        _SEEN.append((self.path, payload))
        if self.path != "/v2/scrape":
            self.send_response(404)
            self.end_headers()
            return
        raw, content_type = _reply_for(str(payload.get("url") or ""))
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def fake_dock():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Dock)
    _SEEN.clear()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", _SEEN
    finally:
        server.shutdown()
        server.server_close()


def test_scrape_ignores_a_non_numeric_status_code(fake_dock) -> None:
    base_url, _seen = fake_dock

    record = FirecrawlPort(base_url=base_url).scrape("https://page.test/weird-status")

    assert record.text == "Dock body"
    assert "status_code" not in record.fields


def test_scrape_rejects_a_malformed_target_url(fake_dock) -> None:
    base_url, seen = fake_dock

    with pytest.raises(PortError, match="bad target URL"):
        FirecrawlPort(base_url=base_url).scrape("http://[bad")

    assert seen == []


def test_scrape_reports_an_unreachable_dock() -> None:
    # Bound but never listening: the port is reserved and every connect is refused.
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        base_url = f"http://127.0.0.1:{reserved.getsockname()[1]}"
        with pytest.raises(PortError, match="unreachable") as exc_info:
            FirecrawlPort(base_url=base_url, timeout=1.0).scrape("https://page.test/guide")

    assert base_url in str(exc_info.value)


def test_scrape_rejects_a_non_json_reply(fake_dock) -> None:
    base_url, _seen = fake_dock

    with pytest.raises(PortError, match="non-JSON"):
        FirecrawlPort(base_url=base_url).scrape("https://page.test/plain")


def test_scrape_rejects_a_json_reply_that_is_not_an_object(fake_dock) -> None:
    base_url, _seen = fake_dock

    with pytest.raises(PortError, match="not an object"):
        FirecrawlPort(base_url=base_url).scrape("https://page.test/list")


def test_scrape_drops_markdown_links_that_are_not_urls(fake_dock) -> None:
    base_url, _seen = fake_dock

    record = FirecrawlPort(base_url=base_url).scrape("https://page.test/no-url-links")

    # Relative, mailto and fragment targets are dropped; a root-relative path is not.
    assert record.fields["links"] == ["https://page.test/p"]


def test_scrape_caps_links_lifted_from_markdown(fake_dock) -> None:
    base_url, _seen = fake_dock

    record = FirecrawlPort(base_url=base_url).scrape("https://page.test/many-links")

    assert len(record.fields["links"]) == 300
    assert record.fields["links"][0] == "https://page.test/l0"
    assert record.fields["links"][-1] == "https://page.test/l299"


WORKER_PAGE = (
    b"<html><head><title>Worker fixture</title></head>"
    b"<body><p>This local fixture page carries enough plain text "
    b"to count as usable content.</p></body></html>"
)


class _LocalOrigin(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        origin = f"http://127.0.0.1:{getattr(self.server, 'server_port', 0)}"
        if self.path.startswith("/robots"):
            body = f"User-agent: *\nAllow: /\nSitemap: {origin}/sitemap.xml\n".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.startswith("/sitemap"):
            body = (
                "<?xml version='1.0' encoding='UTF-8'?>"
                "<urlset xmlns='http://www.sitemaps.org/schemas/sitemap/0.9'>"
                f"<url><loc>{origin}/a.html</loc></url>"
                "</urlset>"
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/xml")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.startswith("/a.html"):
            body = (
                "<html><head><title>A</title></head><body>"
                "<p>Level one page with enough usable prose to pass the content "
                "policy check that the pipeline applies to every fetched page.</p>"
                f'<a href="{origin}/b.html">next</a>'
                "</body></html>"
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.startswith("/redir"):
            # A malformed Location header makes the fetch lane raise ValueError,
            # which the batch contract must contain to one row.
            self.send_response(302)
            self.send_header("Location", "http://[bad")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(WORKER_PAGE)))
        self.end_headers()
        self.wfile.write(WORKER_PAGE)

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def local_origin():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _LocalOrigin)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def test_crawl_one_returns_a_result_per_request_in_its_own_loop(local_origin) -> None:
    first = _crawl_one(
        CrawlRequest(
            schema_version=1,
            url=f"{local_origin}/page",
            request_id="cov-one",
            allow_local_fixture=True,
            cache_mode="bypass",
        )
    )
    second = _crawl_one(
        CrawlRequest(
            schema_version=1,
            url=f"{local_origin}/page",
            request_id="cov-two",
            allow_local_fixture=True,
            cache_mode="bypass",
        )
    )

    assert isinstance(first, CrawlResult)
    assert (first.status, first.request_id) == ("ok", "cov-one")
    assert first.fields["title"] == "Worker fixture"
    assert "usable content" in first.fields["text"]
    assert (second.status, second.request_id) == ("ok", "cov-two")


def test_crawl_many_keeps_crawling_when_one_row_raises(local_origin) -> None:
    bad = CrawlRequest(
        schema_version=1,
        url=f"{local_origin}/redir",
        request_id="cov-bad",
        allow_local_fixture=True,
        cache_mode="bypass",
        deadline_s=5.0,
    )
    good = CrawlRequest(
        schema_version=1,
        url=f"{local_origin}/page",
        request_id="cov-good",
        allow_local_fixture=True,
        cache_mode="bypass",
        deadline_s=5.0,
    )

    results = asyncio.run(crawl_many([bad, good], shared_limiters={}))
    by_id = {result.request_id: result for result in results}

    assert len(results) == 2
    assert by_id["cov-bad"].status == "error"
    assert by_id["cov-bad"].errors == ["Invalid IPv6 URL"]
    assert by_id["cov-good"].status == "ok"
    assert "usable content" in by_id["cov-good"].fields["text"]


def test_crawl_frontier_rejects_a_non_http_seed() -> None:
    with pytest.raises(ValueError, match=r"http\(s\) URL with a host"):
        asyncio.run(crawl_frontier("ftp://page.test/feed.xml"))


def test_crawl_frontier_follows_page_links_only_when_depth_is_set(local_origin) -> None:
    shallow = asyncio.run(
        crawl_frontier(
            local_origin + "/", max_urls=8,
            allow_local_fixture=True, cache_mode="bypass",
        )
    )
    assert local_origin + "/b.html" not in [row.url for row in shallow]

    deep = asyncio.run(
        crawl_frontier(
            local_origin + "/", max_urls=8, depth=1,
            allow_local_fixture=True, cache_mode="bypass",
        )
    )
    urls = [row.url for row in deep]
    assert local_origin + "/a.html" in urls
    assert local_origin + "/b.html" in urls
