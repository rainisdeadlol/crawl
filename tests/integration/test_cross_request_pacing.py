"""Per-host pacing: public crawl_many path first, then the port primitive.

Two rows to one host must take their tokens from ONE ``AsyncLimiter`` object.
The public-path test injects a counting limiter into the registry that
``crawl_many`` must hand to every row's port: two acquires on that single
object prove the wiring. A fresh private bucket per row leaves the counter at
zero, which is the pacing wiring defect. Local fixtures only.
"""

import asyncio
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from aiolimiter import AsyncLimiter

from crawl.adapters.http import _HOST_PERIOD_S, _HOST_RATE, HttpFetchPort
from crawl.api import crawl_many


class _CountingLimiter(AsyncLimiter):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.acquires = 0

    async def acquire(self, amount=1):
        self.acquires += 1
        return await super().acquire(amount)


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


class _OK(_Handler):
    def do_GET(self):
        body = b"<html><body><p>paced fixture</p></body></html>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def test_two_crawl_many_rows_share_one_host_limiter(local_page, make_request):
    base = local_page.rsplit("/", 1)[0]
    requests = [
        make_request(f"{base}/one", "pace-one", cache_mode="bypass"),
        make_request(f"{base}/two", "pace-two", cache_mode="bypass"),
    ]
    shared: dict[str, AsyncLimiter] = {
        "127.0.0.1": _CountingLimiter(_HOST_RATE, _HOST_PERIOD_S),
    }

    results = asyncio.run(crawl_many(requests, shared_limiters=shared, max_workers=1))

    assert [r.status for r in results] == ["ok", "ok"], [r.errors for r in results]
    limiter = shared["127.0.0.1"]
    assert limiter.acquires == 2, (
        "both rows must take their token from this one host limiter object; "
        f"the object saw {limiter.acquires} acquires"
    )
    assert set(shared) == {"127.0.0.1"}, shared


def test_two_ports_with_one_registry_share_a_limiter():
    shared: dict[str, AsyncLimiter] = {}
    first = HttpFetchPort(shared_limiters=shared)
    second = HttpFetchPort(shared_limiters=shared)

    assert first._limiter_for("https://host.test/a") is second._limiter_for(
        "https://host.test/b"
    )
    assert set(shared) == {"host.test"}
    # With no registry injected each port owns a private bucket: the default
    # must not silently share across instances.
    assert HttpFetchPort()._limiter_for("https://host.test/a") is not shared[
        "host.test"
    ]


async def _drain_and_fetch(limiter, ports, url, count):
    # The no-burst bucket holds one token; spending it stands in for the row
    # that already fired this second.
    await limiter.acquire()
    return await asyncio.gather(*(ports[i % 2].fetch(url) for i in range(count)))


def test_eight_rapid_attempts_are_paced_by_the_shared_limiter():
    shared: dict[str, AsyncLimiter] = {}
    ports = [
        HttpFetchPort(allow_local_fixture=True, timeout=5, shared_limiters=shared),
        HttpFetchPort(allow_local_fixture=True, timeout=5, shared_limiters=shared),
    ]

    with _running(_OK) as server:
        url = _url(server)
        limiter = ports[0]._limiter_for(url)
        # The drain stands in for the rows that already fired this second:
        # the bucket is spent, so all eight attempts queue behind the refill.
        started = time.monotonic()
        records = asyncio.run(_drain_and_fetch(limiter, ports, url, 8))
        elapsed = time.monotonic() - started

    assert [record.status for record in records] == [200] * 8
    assert len(shared) == 1
    assert 0.7 <= elapsed < 4.0, (
        f"8 fetches across 2 ports took {elapsed:.2f}s; "
        "one shared 8/s bucket needs about 1.0s"
    )
