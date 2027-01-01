"""Hedged GETs for the read fan-out path (steal: p95 tail, not retries).

The fixture's first request is slow and every later one is fast, so a hedge
that works must return in about the delay plus one fast round trip instead of
waiting out the slow primary. The kill switch must restore the old
one-request shape.
"""

import asyncio
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from aiolimiter import AsyncLimiter

from crawl.adapters.http import HttpFetchPort


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def _body(self):
        hits.append(time.monotonic())
        if len(hits) == 1 and SLOW_FIRST:
            time.sleep(0.20)
        body = b"hedged-ok"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command == "GET":
            self.wfile.write(body)

    do_GET = _body
    do_HEAD = _body


hits: list[float] = []
SLOW_FIRST = True


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass


@contextmanager
def _running():
    global hits, SLOW_FIRST
    hits = []
    SLOW_FIRST = True
    server = _Server(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _port() -> HttpFetchPort:
    # The host bucket is orthogonal to the tail; keep it off the measurement.
    return HttpFetchPort(
        allow_local_fixture=True,
        timeout=2,
        limiter=AsyncLimiter(10_000, 1.0),
    )


def test_slow_fetch_starts_a_backup_and_returns_first_success(monkeypatch):
    monkeypatch.setattr("crawl.adapters.http._HEDGE_DELAY_S", 0.02)
    with _running() as url:
        port = _port()
        started = time.perf_counter()
        record = asyncio.run(port.fetch(url))
        elapsed = time.perf_counter() - started
        count = len(hits)
    assert record.status == 200
    assert record.body == b"hedged-ok"
    assert count >= 2, "a slow primary must start a backup"
    # slow primary is 200ms; the fast backup answers in ~2ms, so the hedge
    # must return well before the primary would have.
    assert elapsed < 0.15, f"hedge did not beat the slow primary: {elapsed:.3f}s"


def test_fast_fetch_never_hedges(monkeypatch):
    monkeypatch.setattr("crawl.adapters.http._HEDGE_DELAY_S", 0.02)
    with _running() as url:
        # first request already fast: flip the fixture before fetching
        global SLOW_FIRST
        SLOW_FIRST = False
        record = asyncio.run(_port().fetch(url))
        count = len(hits)
    assert record.status == 200
    assert count == 1, f"a fast primary must not pay hedge load, saw {count}"


def test_crawl_hedge_zero_kills_the_backup(monkeypatch):
    monkeypatch.setenv("CRAWL_HEDGE", "0")
    monkeypatch.setattr("crawl.adapters.http._HEDGE_DELAY_S", 0.02)
    with _running() as url:
        started = time.perf_counter()
        record = asyncio.run(_port().fetch(url))
        elapsed = time.perf_counter() - started
        count = len(hits)
    assert record.status == 200
    assert count == 1, f"CRAWL_HEDGE=0 must send one request, saw {count}"
    assert elapsed >= 0.18, "kill switch must restore the un-hedged latency"
