import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from crawl.schema import CrawlRequest

PAGE = (
    b"<html><head><title>Crawl Fixture</title></head>"
    b"<body><p>Hello from the local fixture page, a small crawl fixture.</p>"
    b"</body></html>"
)


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(PAGE)))
        self.end_headers()
        self.wfile.write(PAGE)

    def log_message(self, format, *args):
        pass


@pytest.fixture
def local_page():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}/page"
    yield url
    server.shutdown()
    server.server_close()


@pytest.fixture
def mutable_page():
    """(url, state): replace state["body"] between crawls to fake a change."""
    state = {"body": PAGE}

    class _MutableHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = state["body"]
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), _MutableHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}/page"
    yield url, state
    server.shutdown()
    server.server_close()


@pytest.fixture
def make_request():
    def _make(url, request_id="req-1", **kw):
        return CrawlRequest(
            schema_version=1, url=url, request_id=request_id,
            allow_local_fixture=True, **kw,
        )
    return _make
