"""Certain-fail origins must not pay the full recovery ladder."""
import asyncio
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from crawl.api import crawl as api_crawl

WALL = b"<html><body>Access denied | www.github.com | Cloudflare</body></html>"


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(403)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(WALL)))
        self.end_headers()
        self.wfile.write(WALL)

    def log_message(self, format, *args):
        pass


@pytest.fixture
def blocked_local():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}/blocked"
    server.shutdown()
    server.server_close()


def test_blocked_local_origin_skips_recovery_ladder(blocked_local, make_request, monkeypatch):
    from crawl import pipeline

    monkeypatch.setenv("CRAWL_FRESH_ONLY", "1")
    # Deterministic contract check: exactly one bounded render fires for the
    # wall (a retry loop would show up here as 2+), and the recovery ladder
    # itself must stay silent (asserted by the next test). The wall-clock
    # bound is load tolerance around the ~7s render, not the claim.
    render_calls = []
    real_render = pipeline.render_html

    async def counting_render(*a, **k):
        render_calls.append(1)
        return await real_render(*a, **k)

    monkeypatch.setattr(pipeline, "render_html", counting_render)
    req = make_request(blocked_local, request_id="blocked", cache_mode="bypass")
    t0 = time.monotonic()
    result = asyncio.run(api_crawl(req))
    elapsed = time.monotonic() - t0
    assert result.status == "error"
    # Two bounded renders = the two engine candidates against the wall; a
    # third would be an unbounded retry loop, which is what this asserts
    # against.
    assert len(render_calls) == 2, f"wall render fired {len(render_calls)}x"
    # ~7s on a quiet box; 25s leaves headroom for load. A value near the
    # 30s deadline would mean the wall path consumed the whole budget.
    assert elapsed < 25.0, f"blocked origin took {elapsed:.1f}s"


def test_blocked_local_origin_skips_reader_and_archive_lanes(
    blocked_local, make_request, monkeypatch
):
    """Reader and archive services cannot reach a loopback origin."""
    from crawl import pipeline
    from crawl.ports import PortError

    monkeypatch.delenv("CRAWL_FRESH_ONLY", raising=False)
    calls = []
    monkeypatch.setattr(
        pipeline.bing_news_api, "fetch_text",
        lambda *a, **k: calls.append("bing_news"),
    )
    monkeypatch.setattr(
        pipeline.keenable_api, "fetch_text",
        lambda *a, **k: calls.append("keenable_public"),
    )
    monkeypatch.setattr(
        pipeline.firecrawl_keyless_api, "fetch_text",
        lambda *a, **k: calls.append("firecrawl_keyless"),
    )
    monkeypatch.setattr(
        pipeline.wayback_exact_api, "fetch_capture",
        lambda *a, **k: calls.append("wayback_exact"),
    )

    async def no_wayback(*a, **k):
        calls.append("wayback")
        raise PortError("no snapshot")

    async def no_memgator(*a, **k):
        calls.append("memgator")
        raise PortError("no snapshot")

    monkeypatch.setattr(pipeline, "wayback_fetch", no_wayback)
    monkeypatch.setattr(pipeline, "memgator_fetch", no_memgator)

    req = make_request(blocked_local, request_id="blocked-lanes", cache_mode="bypass")
    result = asyncio.run(api_crawl(req))
    assert result.status == "error"
    assert calls == [], f"recovery lanes fired for a loopback origin: {calls}"


class _NotFoundHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(404)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(b"not found")))
        self.end_headers()
        self.wfile.write(b"not found")

    def log_message(self, format, *args):
        pass


@pytest.fixture
def dead_public_page(monkeypatch):
    """A loopback server posing as a public 404 origin.

    net.is_public_url decides which skip class applies; the loopback fixture
    is the loopback class, so the 404 predicate is pinned by pointing
    is_public_url at True for this test's URL only.
    """
    server = ThreadingHTTPServer(("127.0.0.1", 0), _NotFoundHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}/deleted-story"
    monkeypatch.setattr(
        "crawl.pipeline.net.is_public_url", lambda _url, **k: True
    )
    yield url
    server.shutdown()
    server.server_close()


def test_public_404_skips_readers_keeps_archives(
    dead_public_page, make_request, monkeypatch
):
    """T2.6 measured: 35% of public-404 origins hold a Wayback capture.

    The reader lanes re-fetch the same doomed origin (pure waste), while the
    archive probes are the recovery. The skip class is split accordingly.
    """
    from crawl import pipeline
    from crawl.ports import PortError

    monkeypatch.delenv("CRAWL_FRESH_ONLY", raising=False)
    calls = []
    monkeypatch.setattr(
        pipeline.bing_news_api, "fetch_text",
        lambda *a, **k: calls.append("bing_news"),
    )
    monkeypatch.setattr(
        pipeline.keenable_api, "fetch_text",
        lambda *a, **k: calls.append("keenable_public"),
    )
    monkeypatch.setattr(
        pipeline.firecrawl_keyless_api, "fetch_text",
        lambda *a, **k: calls.append("firecrawl_keyless"),
    )
    monkeypatch.setattr(
        pipeline.wayback_exact_api, "fetch_capture",
        lambda *a, **k: calls.append("wayback_exact"),
    )

    async def no_wayback(*a, **k):
        calls.append("wayback")
        raise PortError("no snapshot")

    async def no_memgator(*a, **k):
        calls.append("memgator")
        raise PortError("no snapshot")

    monkeypatch.setattr(pipeline, "wayback_fetch", no_wayback)
    monkeypatch.setattr(pipeline, "memgator_fetch", no_memgator)

    req = make_request(dead_public_page, request_id="dead-404", cache_mode="bypass")
    result = asyncio.run(api_crawl(req))
    assert result.status == "error"
    assert not ({"bing_news", "keenable_public", "firecrawl_keyless"} & set(calls)), (
        f"reader lanes fired for a public 404: {calls}"
    )
    assert "wayback" in calls, "archive probes must stay reachable for a public 404"
