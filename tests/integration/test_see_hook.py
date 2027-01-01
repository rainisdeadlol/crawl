"""SEE hook end-to-end: a commerce page through the real pipeline gains a
`see` field with provenance; a non-commerce page gains nothing. Kill switch
covered at unit level (tests/see/test_pipeline_hook.py); this file proves the
pipeline wiring on the public crawl() seam."""
import asyncio
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from crawl.api import crawl
from crawl.schema import CrawlRequest

STORE_PAGE = b"""<!DOCTYPE html><html><head><title>Trail Shoe</title>
<script type="application/ld+json">
{"@type": "Product", "name": "Trail Shoe", "offers": {"price": "129.00", "priceCurrency": "USD"}}
</script></head>
<body><h1>Trail Shoe</h1><p>Lightweight hiking shoe with a grip sole and a
waterproof membrane, built for long ridge days and muddy valley runs alike,
with a wide toe box and a rock plate underfoot.</p>
<button>Add to cart</button><span class="price">$129.00</span></body></html>"""

ARTICLE_PAGE = b"""<!DOCTYPE html><html><head><title>On pricing</title></head>
<body><article><h2>Why gadgets cost more</h2>
<p>The gadget launched at $129.00 last year and now lists for $99.00 in most
stores, which analysts say reflects supply catching up with demand across
every major market, with more price cuts expected before the holiday season
arrives and retailers clear their warehouses for the new models arriving
early next year. The report runs long and covers every angle of the story
with interviews from analysts, retailers and a handful of factory towns.</p>
</article></body></html>"""


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = STORE_PAGE if self.path == "/p" else ARTICLE_PAGE
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


@pytest.fixture
def store_base():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def _crawl(url):
    request = CrawlRequest(
        schema_version=1,
        url=url,
        request_id="see-hook",
        allow_local_fixture=True,
        cache_mode="bypass",
        retry_on_error=False,
    )
    return asyncio.run(crawl(request))


def test_commerce_page_gains_see_field_with_provenance(store_base):
    result = _crawl(f"{store_base}/p")
    assert result.status == "ok", result.errors
    see = result.fields.get("see")
    assert isinstance(see, dict) and see["products"], result.fields.keys()
    product = see["products"][0]
    assert product["fields"]["price"]["value"].startswith("129"), product
    assert product["fields"]["title"]["value"] == "Trail Shoe"
    assert product["fields"]["price"]["source"] == "json_ld"


def test_article_page_ships_no_see_field(store_base):
    result = _crawl(f"{store_base}/a")
    assert result.status == "ok", result.errors
    assert "see" not in result.fields
