"""Source-map mining: proven on a local map, then proven on the public crawl path."""

from __future__ import annotations

import asyncio
import base64
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from crawl import crawl
from crawl._internal import datamine
from crawl.adapters.extract import TrafilaturaExtractPort
from crawl.schema import CrawlRequest

MINED = "Mined source map prose is readable here"


def _sourcemap_uri() -> str:
    smap = json.dumps(
        {
            "version": 3,
            "sources": ["src/app.jsx"],
            "names": [],
            "mappings": "",
            "sourcesContent": [f'export const label = "{MINED}";'],
        }
    )
    payload = base64.b64encode(smap.encode("utf-8")).decode("ascii")
    return f"data:application/json;charset=utf-8;base64,{payload}"


def _line_comment() -> str:
    return f"//# sourceMappingURL={_sourcemap_uri()}"


def _html(
    comment: str, text: str = "Short page text that clears the content gate.", *, script: bool = True
) -> bytes:
    tail = f"<script>{comment}</script>" if script else f"<!-- {comment} -->"
    return (
        "<html><head><title>Fixture</title></head>"
        f"<body><p>{text}</p>{tail}</body></html>"
    ).encode()


@pytest.fixture
def body_server():
    """Loopback HTTP server serving the byte bodies tests register by path."""
    routes: dict[str, bytes] = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = routes.get(self.path)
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


def _request(url: str, request_id: str, **kwargs) -> CrawlRequest:
    return CrawlRequest(
        schema_version=1,
        url=url,
        request_id=request_id,
        cache_mode="bypass",
        allow_local_fixture=True,
        **kwargs,
    )


def test_miner_recovers_string_from_local_data_uri_map():
    # Canary: a data: URI must decode locally; any network call fails here.
    def no_network(url: str) -> str:
        raise RuntimeError(f"network fetch attempted: {url}")

    body = f"<html><body><script>{_line_comment()}</script></body></html>"
    found = datamine.mine_source_maps(body, fetch=no_network, max_maps=2)
    assert MINED in found


def test_public_crawl_appends_sourcemap_prose(body_server):
    routes, base = body_server
    routes["/short"] = _html(_line_comment())
    result = asyncio.run(crawl(_request(f"{base}/short", "smap-short")))
    assert result.status == "ok"
    assert MINED in result.fields["text"]


def test_public_crawl_leaves_long_text_alone(body_server):
    routes, base = body_server
    # Distinct sentences: the final-text dedup collapses verbatim repeats,
    # which would mask the length gate this test exists to check.
    text = " ".join(
        [
            "This page already carries enough prose for the reader to follow.",
            "The paragraphs describe a fixture with no source map attached.",
            "Every sentence here stays unique so extraction keeps the length.",
            "Nothing in this body should trigger any supplementary mining.",
        ]
    )
    routes["/long"] = _html(_line_comment(), text=text)
    result = asyncio.run(crawl(_request(f"{base}/long", "smap-long")))
    assert result.status == "ok"
    assert len(result.fields["text"]) >= 200
    assert MINED not in result.fields["text"]


def test_source_mapping_url_field_triggers_public_crawl(body_server, monkeypatch):
    routes, base = body_server
    # Block comment: no "//# sourceMappingURL=" bytes, so only the extracted
    # field can trigger the lane.
    routes["/field"] = _html(f"/*# sourceMappingURL={_sourcemap_uri()} */", script=False)
    original = TrafilaturaExtractPort.extract

    def with_field(self, body, url):
        record = original(self, body, url)
        record.fields["source_mapping_url"] = "app.js.map"
        return record

    monkeypatch.setattr(TrafilaturaExtractPort, "extract", with_field)
    result = asyncio.run(crawl(_request(f"{base}/field", "smap-field")))
    assert result.status == "ok"
    assert MINED in result.fields["text"]


def test_mining_timeout_does_not_fail_public_row(body_server, monkeypatch):
    routes, base = body_server
    # No <script>: keeps the browser-fallback lane out so the measured row
    # duration isolates the mining timeout.
    routes["/slow"] = _html(_line_comment(), script=False)
    calls = []

    def slow(*args, **kwargs):
        calls.append(1)
        time.sleep(4)
        return [MINED]

    monkeypatch.setattr(datamine, "mine_source_maps", slow)

    async def timed():
        request = _request(f"{base}/slow", "smap-slow", deadline_s=1.0)
        start = time.monotonic()
        result = await crawl(request)
        return result, time.monotonic() - start

    result, row_s = asyncio.run(timed())
    assert calls, "public crawl never reached the miner"
    assert result.status == "ok"
    assert MINED not in result.fields["text"]
    assert row_s < 3.0
