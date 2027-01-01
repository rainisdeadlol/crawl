"""Content gate: filler and interstitial pages are errors, not successes."""
from __future__ import annotations

import asyncio
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from crawl.api import crawl as api_crawl
from crawl.schema import CrawlRequest

ARTICLE = b"""<!DOCTYPE html><html><head><title>Harbor cranes</title></head>
<body><article><h1>How harbor cranes move containers</h1>
<p>Each quay crane lifts a steel box from a ship and sets it on a trailer in
under a minute. The operator sits in a cab forty meters up, watching spreaders
lock onto corner castings while crane drivers below reverse into position.
A busy terminal moves twenty thousand boxes a day, and a single missed lock
costs the whole berth its schedule.</p></article></body></html>"""

# One interstitial marker only, so the challenge lane does not catch it and
# this page reaches the content gate with HTTP 200.
INTERSTITIAL = b"""<!DOCTYPE html><html><head><title>Just a moment</title></head>
<body><h1>Just a moment...</h1>
<p>Please wait while we verify your browser.</p><p>Ray ID: 7f3a9c21</p>
</body></html>"""

# Too little prose to clear the length floor, but real table rows count.
TABLE_ONLY = b"""<!DOCTYPE html><html><head><title>Tiny table</title></head>
<body><table><tr><td>a</td><td>b</td></tr><tr><td>c</td><td>d</td></tr></table>
</body></html>"""


def _serve(body: bytes):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}/page"

    def close() -> None:
        server.shutdown()
        server.server_close()

    return url, close


def _crawl(url: str, request_id: str):
    request = CrawlRequest(
        schema_version=1,
        url=url,
        request_id=request_id,
        cache_mode="bypass",
        allow_local_fixture=True,
    )
    return asyncio.run(api_crawl(request))


def test_real_article_is_ok() -> None:
    url, close = _serve(ARTICLE)
    try:
        result = _crawl(url, "article-1")
    finally:
        close()
    assert result.status == "ok", result.errors
    assert "containers" in result.fields["text"]


def test_interstitial_is_an_error() -> None:
    url, close = _serve(INTERSTITIAL)
    try:
        result = _crawl(url, "interstitial-1")
    finally:
        close()
    assert result.status == "error", f"filler reported as success: {result.fields!r}"
    assert result.errors


def test_table_rows_count_as_content() -> None:
    url, close = _serve(TABLE_ONLY)
    try:
        result = _crawl(url, "table-1")
    finally:
        close()
    assert result.status == "ok", result.errors
