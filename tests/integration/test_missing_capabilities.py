"""Public-path coverage for secondary recovery capabilities."""
from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from crawl import crawl, crawl_frontier
from crawl.schema import CrawlRequest

FEED = b"""<?xml version="1.0"?><rss version="2.0"><channel>
<title>Feed title</title><item><title>First article headline</title>
<description>Feed body with enough words to be useful here.</description></item>
</channel></rss>"""

TABLE = b"""<html><body><table><tr><td rowspan="2">Group A</td><td>One</td></tr>
<tr><td>Two</td></tr></table><template><p>Template prose that must survive.</p></template>
</body></html>"""

PRODUCT = json.dumps({"title": "Widget product", "variants": [{"title": "Blue"}]}).encode()

THIN = b"""<html><body>
<script>var endpoint = "/api/extra.json";</script>
<iframe src="/frame.html"></iframe>
<link rel="alternate" type="application/json+oembed" href="/oembed.json">
<p>short</p></body></html>"""

EXTRA = b"API payload with unique marker ALPHAENDPOINT"
FRAME = b"<html><body>FRAME content with unique marker BRAVOIFRAME</body></html>"
OEMBED = b'{"title":"Video headline","author_name":"Channel"}'


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/cookie-start":
            self.send_response(302)
            self.send_header("Location", "/cookie-show")
            self.send_header("Set-Cookie", "sid=COOKIEMARKER; Path=/")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.path == "/cookie-show":
            body = (
                "You carry " + (self.headers.get("Cookie") or "no cookie")
                + " across this redirect chain, with enough prose to be usable."
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        bodies = {
            "/feed.xml": FEED,
            "/table.html": TABLE,
            "/products/widget.js": PRODUCT,
            "/thin.html": THIN,
            "/api/extra.json": EXTRA,
            "/frame.html": FRAME,
            "/oembed.json": OEMBED,
            "/watch": b"<html><body>video shell page with a short title and some filler prose</body></html>",
            "/api/timedtext": b"<transcript><text>TRANSCRIPT MARKER hello</text></transcript>",
            "/api/v3/questions": b'{"items":[{"title":"StackExchange question"}]}',
            "/page1": b"<html><body>First discovered page with enough prose to pass the gate.</body></html>",
            "/page2": b"<html><body>Second discovered page with enough prose to pass the gate.</body></html>",
        }
        from urllib.parse import urlsplit

        path = urlsplit(self.path).path
        if path == "/sitemap.xml":
            host = self.headers.get("Host", "127.0.0.1")
            body = (
                '<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                f"<url><loc>http://{host}/page1</loc></url>"
                f"<url><loc>http://{host}/page2</loc></url></urlset>"
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/xml")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        body = bodies.get(path, b"unknown")
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


@pytest.fixture(scope="module")
def server():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def fetch(base, path, rid):
    req = CrawlRequest(
        schema_version=1, url=base + path, request_id=rid,
        allow_local_fixture=True, cache_mode="bypass",
    )
    return asyncio.run(crawl(req))


def test_feed_items_reach_result(server):
    result = fetch(server, "/feed.xml", "feed")
    assert result.status == "ok"
    assert "First article headline" in result.fields["text"]


def test_rowspan_and_template_helpers(server):
    result = fetch(server, "/table.html", "table")
    assert result.status == "ok"
    assert "Template prose" in result.fields["text"]


def test_shopify_specialist(server):
    result = fetch(server, "/products/widget.js", "product")
    assert result.status == "ok"
    assert "Widget product" in result.fields["text"]


def test_api_endpoint_mining(server):
    result = fetch(server, "/thin.html", "api")
    assert result.status == "ok"
    assert "ALPHAENDPOINT" in result.fields["text"]


def test_iframe_recovery(server):
    result = fetch(server, "/thin.html", "iframe")
    assert result.status == "ok"
    assert "BRAVOIFRAME" in result.fields["text"]


def test_oembed_video_metadata(server):
    result = fetch(server, "/thin.html", "video")
    assert result.status == "ok"
    assert "Video headline" in result.fields["text"]


def test_cookie_survives_redirect(server):
    result = fetch(server, "/cookie-start", "cookie")
    assert result.status == "ok"
    assert "COOKIEMARKER" in result.fields["text"]


def test_youtube_transcript(server):
    result = fetch(server, "/watch?v=abcdef1234", "yt")
    assert result.status == "ok"
    assert "TRANSCRIPT MARKER" in result.fields["text"]


def test_stackexchange_specialist(server):
    result = fetch(server, "/api/v3/questions", "se")
    assert result.status == "ok"
    assert "StackExchange question" in result.fields["text"]


def test_sub_pages_from_frontier(server):
    results = asyncio.run(
        crawl_frontier(
            server + "/sitemap.xml", max_urls=2,
            allow_local_fixture=True,
        )
    )
    assert all(
        any("/page1" in u for u in r.fields["sub_pages"]) for r in results
    )
