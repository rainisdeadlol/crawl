import asyncio
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from crawl.api import crawl_frontier

PAGE = (
    b"<html><head><title>Frontier Page</title></head>"
    b"<body><p>frontier fixture content, a short article the frontier "
    b"discovers and reads.</p></body></html>"
)


class _Handler(BaseHTTPRequestHandler):
    routes: dict[str, bytes] = {}
    content_type = "text/html; charset=utf-8"

    def do_GET(self):
        body = self.routes.get(self.path)
        if body is None:
            self.send_error(404)
            return
        ctype = (
            "application/xml"
            if self.path.endswith(".xml")
            else "text/plain"
            if self.path.endswith(".txt")
            else self.content_type
        )
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


@pytest.fixture
def site():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    _Handler.routes = {
        "/": PAGE,
        "/robots.txt": f"Sitemap: {base}/sitemap.xml\n".encode(),
        "/sitemap.xml": (
            '<?xml version="1.0"?>'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            f"<url><loc>{base}/page1</loc></url>"
            f"<url><loc>{base}/page2</loc></url>"
            f"<url><loc>{base}/page3</loc></url>"
            "</urlset>"
        ).encode(),
        "/page1": PAGE,
        "/page2": PAGE,
        "/page3": PAGE,
    }
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield base
    server.shutdown()
    server.server_close()
    _Handler.routes = {}


def test_frontier_discovers_and_crawls(site):
    results = asyncio.run(
        crawl_frontier(site + "/", max_urls=10, allow_local_fixture=True, cache_mode="bypass")
    )
    urls = {r.url for r in results}
    assert {site + "/page1", site + "/page2", site + "/page3"} <= urls
    assert all(r.status == "ok" for r in results)
    assert all("frontier fixture content" in r.fields["text"] for r in results)


def test_frontier_respects_max_urls(site):
    results = asyncio.run(
        crawl_frontier(site + "/", max_urls=2, allow_local_fixture=True, cache_mode="bypass")
    )
    assert len(results) == 2


def test_frontier_falls_back_to_seed_without_sitemap():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    _Handler.routes = {"/lonely": PAGE}
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        results = asyncio.run(
            crawl_frontier(base + "/lonely", allow_local_fixture=True, cache_mode="bypass")
        )
    finally:
        server.shutdown()
        server.server_close()
        _Handler.routes = {}
    assert len(results) == 1
    assert results[0].status == "ok"
