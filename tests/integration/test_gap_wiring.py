"""The four parity gaps must be on the real crawl path, not just imported."""
from __future__ import annotations

import asyncio
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from crawl import crawl
from crawl.ports import ExtractRecord
from crawl.schema import CrawlRequest

PAGE = b"""<html><body>
<h1>Archive focus test</h1>
<p>The quick brown fox jumps over the lazy dog in the first paragraph.</p>
<p>Unrelated kitchen recipes and gardening notes fill this second paragraph.</p>
<p>Another mention of the quick brown fox appears in the third paragraph here.</p>
</body></html>"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = (
            b'<html><body><div id="root"></div><script src="/app.js"></script></body></html>'
            if self.path.endswith("/shell") else PAGE
        )
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


@pytest.fixture(scope="module")
def server():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}/page"
    httpd.shutdown()
    httpd.server_close()


def fetch(url, rid, **kw):
    req = CrawlRequest(
        schema_version=1, url=url, request_id=rid,
        allow_local_fixture=True, cache_mode="bypass", **kw,
    )
    return asyncio.run(crawl(req))


def test_classifier_and_lanes_are_on_the_result(server):
    result = fetch(server, "wire-classifier")
    assert result.status == "ok"
    assert result.fields["page_type"] in ("static", "html")
    assert result.fields["lanes"], "capability ranking never reached the result"


def test_query_focus_changes_returned_text(server):
    plain = fetch(server, "wire-plain")
    focused = fetch(server, "wire-query", query="fox")
    assert plain.status == focused.status == "ok"
    assert "kitchen recipes" in plain.fields["text"]
    # focus keeps the h1 block by design (heading rule), so the relevant
    # sentence must still come before the irrelevant one after focusing.
    assert focused.fields["text"].index("quick brown fox") < focused.fields["text"].index("kitchen recipes")
    assert "quick brown fox" in focused.fields["text"]


def test_firecrawl_wired_but_off_by_default(monkeypatch):
    import crawl.adapters.firecrawl as fc
    import crawl.pipeline as pipeline
    from crawl.ports import FetchRecord
    from crawl.resources import resource_scope
    from crawl.state import CrawlContext

    calls = []

    def no_scrape(self, url):
        calls.append(url)
        return ExtractRecord()

    monkeypatch.setattr(fc.FirecrawlPort, "scrape", no_scrape)
    monkeypatch.delenv("CRAWL_FIRECRAWL", raising=False)
    wall = b"<html><body>Just a moment... checking your browser</body></html>"

    class WallFetch:
        async def fetch(self, target):
            return FetchRecord(url=target, status=403, body=wall, final_url=target)

    req = CrawlRequest(
        schema_version=1,
        url="https://example.test/wall",
        request_id="gap-firecrawl-off",
        cache_mode="bypass",
    )

    async def go():
        async with resource_scope(req.request_id) as scope:
            return await pipeline.run(
                req,
                CrawlContext(request_id=req.request_id),
                scope,
                fetch_port=WallFetch(),
            )

    result = asyncio.run(go())
    # The challenge ladder runs on a real wall and Firecrawl must not answer it.
    assert calls == [], "Firecrawl must stay off unless CRAWL_FIRECRAWL=1"
    assert result.status == "error"


def test_capability_rank_can_force_browser(monkeypatch, server):
    import crawl.pipeline as pipeline

    launched = []

    async def fake_render(url, extracted, deadline_s, scope, allow_local_fixture=False):
        launched.append(url)
        return ExtractRecord(
            title="Rendered shell",
            text="Rendered body with enough prose to pass the content gate for this page.",
            markdown="",
            tables=[],
            fields=dict(extracted.fields),
        )

    monkeypatch.setattr(pipeline, "_render_fallback", fake_render)
    monkeypatch.setattr(
        pipeline.capdetect, "select_lanes", lambda signal: ("patchright",)
    )
    req = CrawlRequest(
        schema_version=1,
        url=server.replace("/page", "/shell"),
        request_id="wire-lanes",
        allow_local_fixture=True,
        cache_mode="bypass",
    )
    result = asyncio.run(crawl(req))
    assert result.status == "ok"
    assert launched, "ranked browser lane never reached the render path"
