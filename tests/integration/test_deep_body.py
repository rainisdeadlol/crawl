"""Thin-extraction recovery and deep-body windowing.

Fixture A is a 60KB page whose trafilatura text is under 2% of the raw body.
Recovery must swap in the lxml full text from the same bytes, no refetch.

Fixture B hides its article in a <template>; trafilatura ships the nav only,
so windows around h2/h3 and table rows must recover the body anchors.
"""
from __future__ import annotations

import asyncio
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from crawl import crawl
from crawl._internal import deepbody
from crawl.adapters.extract import TrafilaturaExtractPort
from crawl.schema import CrawlRequest

PORT = TrafilaturaExtractPort()
URL = "https://news.example.test/deep"
HEADING_ANCHOR = "DeepAnchorHeadingZulu"
ROW_ANCHOR = "DeepRowAnchorQuebec"
FILLER = (
    "Ordinary body prose with enough words to make this section read like a "
    "real article paragraph for the reader today."
)


def _thin_page() -> str:
    # ~58KB of script noise: it inflates the raw body but yields no prose.
    script = "<script>" + "".join(
        f"var chunk{i} = '{'x' * 64}';\n" for i in range(700)
    ) + "</script>"
    nav = "<nav>" + "".join(
        f'<a href="/p/{i}">Nav Item {i}</a>' for i in range(20)
    ) + "</nav>"
    parts = []
    for i in range(22):
        label = HEADING_ANCHOR if i == 10 else f"Deep Section {i} Topic Title Words"
        parts.append(f'<h2 id="sec{i}">{label}</h2>')
        if i < 21:
            parts.append(
                f"<p>{FILLER} Section {i} paragraph one with ordinary words forming readable prose about the topic at hand for this article fixture today.</p>"
                f"<p>{FILLER} Section {i} paragraph two with more ordinary words forming readable prose about the same topic for this article fixture today.</p>"
            )
    parts.append(
        "<table><tr><th>Label</th><th>Count</th></tr>"
        "<tr><td>Alpha Value</td><td>3</td></tr></table>"
    )
    hidden = "<div style='display:none'>" + "".join(parts) + "</div>"
    return (
        "<!doctype html><html lang='en'><head><title>Fixture Journal</title></head>"
        f"<body>{script}{nav}{hidden}</body></html>"
    )


def _template_page() -> str:
    nav = "<nav>" + "Navigation menu item link label words. " * 300 + "</nav>"
    sections = []
    for i in range(6):
        sections.append(
            f'<h2 id="bsec{i}">Deep Section {i} Title Words For This Topic</h2>'
        )
        sections.append(f"<p>{FILLER}</p>")
        sections.append(f"<p>{FILLER}</p>")
        sections.append(
            "<table><tr><th>Name</th><th>N</th><th>Detail</th></tr>"
            f"<tr><td>BROW{i} CellData</td><td>{i}</td><td>detail value {i}</td></tr>"
            "</table>"
        )
    sections.append(f'<h3 id="bdeep">{HEADING_ANCHOR}</h3>')
    sections.append(f"<p>{FILLER}</p>")
    sections.append(f"<p>{FILLER}</p>")
    sections.append(f"<table><tr><td>{ROW_ANCHOR}</td><td>17</td></tr></table>")
    return (
        "<!doctype html><html lang='en'><head><title>Fixture Journal</title></head>"
        f"<body>{nav}<template>{''.join(sections)}</template></body></html>"
    )


class _PageHandler(BaseHTTPRequestHandler):
    page = b""
    requests = 0

    def do_GET(self):
        type(self).requests += 1
        body = type(self).page
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


@pytest.fixture
def thin_server():
    _PageHandler.page = _thin_page().encode()
    _PageHandler.requests = 0
    server = ThreadingHTTPServer(("127.0.0.1", 0), _PageHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/article"
    server.shutdown()
    server.server_close()


def test_public_crawl_recovers_thin_extraction(thin_server):
    """The documented entry point must ship the hidden body's deep anchor."""
    request = CrawlRequest(
        schema_version=1,
        url=thin_server,
        request_id="deep-thin-1",
        cache_mode="bypass",
        allow_local_fixture=True,
    )
    result = asyncio.run(crawl(request))
    assert result.status == "ok", result.errors
    text = result.fields["text"]
    assert HEADING_ANCHOR in text
    assert len(text) > 10_000
    assert _PageHandler.requests == 1, "recovery must reuse the fetched bytes"


def test_deepbody_windows_recover_template_anchors():
    """When trafilatura ships the nav but not the body, windows fill the gap."""
    record = PORT.extract(_template_page().encode(), URL)
    assert HEADING_ANCHOR in record.text
    assert ROW_ANCHOR in record.text


def test_deepbody_never_raises_on_malformed_html():
    # A truncated root tag makes lxml raise ParserError; the pass swallows it.
    assert deepbody.extend("existing prose", "<html") == "existing prose"


def test_deepbody_stops_at_twenty_windows():
    body = "".join(f"<h2>Short heading {i}</h2>" for i in range(80))
    base = "Existing prose. "
    extended = deepbody.extend(base, f"<html><body>{body}</body></html>")
    windows = extended[len(base) + 1 :].split("\n")
    assert len(windows) == 20


def test_deepbody_caps_window_size_and_total():
    body = "".join(
        f"<h2>Section {i} " + "padding words " * 80 + "</h2>" for i in range(100)
    )
    base = "Existing prose. "
    extended = deepbody.extend(base, f"<html><body>{body}</body></html>")
    windows = extended[len(base) + 1 :].split("\n")
    assert len(windows) <= 20
    assert all(len(window) <= 1000 for window in windows)
    assert len(extended) - len(base) <= 20_000
