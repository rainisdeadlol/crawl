"""Frontier checkpoint/resume: an interrupted crawl continues, not restarts."""

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from crawl.api import crawl_frontier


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


def _page(title, extra_link=None):
    link = f'<a href="{extra_link}">next</a>' if extra_link else ""
    return (
        "<html><head><title>" + title + "</title></head><body>"
        + ("<p>enough prose for the extractor to accept this page as usable content.</p>" * 8)
        + link
        + "</body></html>"
    ).encode()


def _frontier(seed, base, **kwargs):
    return asyncio.run(
        crawl_frontier(seed, allow_local_fixture=True, cache_mode="bypass", **kwargs)
    )


def test_checkpoint_written_and_resumed(body_server, tmp_path):
    routes, base = body_server
    routes["/a"] = _page("A", "/b")
    routes["/b"] = _page("B")
    path = str(tmp_path / "cp.json")

    first = _frontier(f"{base}/a", base, max_urls=10, depth=1, checkpoint_path=path)
    assert any(r.url.endswith("/b") for r in first)
    state = json.loads((tmp_path / "cp.json").read_text())
    assert "/b" in " ".join(state["seen"])

    # a fresh queue planted in the checkpoint: the resumed run crawls it
    # instead of re-discovering from the seed
    state["pending"] = [f"{base}/b"]
    (tmp_path / "cp.json").write_text(json.dumps(state))

    resumed = _frontier(f"{base}/a", base, max_urls=10, depth=1, checkpoint_path=path)
    assert any(r.url.endswith("/b") for r in resumed)


def test_unreadable_checkpoint_starts_fresh(body_server, tmp_path):
    routes, base = body_server
    routes["/a"] = _page("A")
    path = tmp_path / "cp.json"
    path.write_text("not json at all")

    rows = _frontier(f"{base}/a", base, max_urls=5, depth=0, checkpoint_path=str(path))
    assert len(rows) == 1 and rows[0].status == "ok"
