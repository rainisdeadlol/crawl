"""Integration gates for retry and per-host pacing.

Local fixtures only: servers bind 127.0.0.1 on ephemeral ports.
"""

import asyncio
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from aiolimiter import AsyncLimiter

from crawl.adapters.http import HttpFetchPort
from crawl.ports import FetchPort, PortError


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass


class _FixtureServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        pass


@contextmanager
def _running(handler_cls):
    server = _FixtureServer(("127.0.0.1", 0), handler_cls)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _url(server):
    return f"http://127.0.0.1:{server.server_address[1]}/"


class _CountingLimiter(AsyncLimiter):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.acquires = 0

    async def acquire(self, amount=1):
        self.acquires += 1
        return await super().acquire(amount)


def test_no_retry_on_non_idempotent_response():
    hits = []

    class _NotFound(_Handler):
        def do_GET(self):
            hits.append(self.path)
            body = b"not found"
            self.send_response(404)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with _running(_NotFound) as server:
        port = HttpFetchPort(allow_local_fixture=True, timeout=2)
        record = asyncio.run(port.fetch(_url(server)))
        assert record.status == 404
        assert record.body == b"not found"

    # A deterministic 4xx is not a transient condition: one request, no
    # backoff, no second hit on the fixture.
    assert len(hits) == 1, f"404 must not be retried, fixture saw {len(hits)} requests"


def test_retry_ceiling_is_respected():
    hits = []
    ceiling = 3.0

    class _Unavailable(_Handler):
        def do_GET(self):
            hits.append(self.path)
            body = b"busy"
            self.send_response(503)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    # Production default: stop before the next retry would pass 45 seconds.
    assert HttpFetchPort().max_delay_s == 45.0

    with _running(_Unavailable) as server:
        limiter = _CountingLimiter(8, 1)
        port = HttpFetchPort(
            allow_local_fixture=True,
            timeout=2,
            max_delay_s=ceiling,
            limiter=limiter,
        )
        assert isinstance(port, FetchPort)
        started = time.monotonic()
        with pytest.raises(PortError):
            asyncio.run(port.fetch(_url(server)))
        elapsed = time.monotonic() - started

    # Same stop rule as the 45s default, scaled down so the test stays fast.
    assert len(hits) >= 2, "the ceiling must still allow at least one retry"
    assert len(hits) == limiter.acquires, (
        "every attempt, retries included, must take a token from the host limiter"
    )
    assert 1.0 <= elapsed < 4.0, f"backoff slept {elapsed:.2f}s"
