"""The ledger must own every Chromium a crawl starts.

Chrome gets its own session, so the worker's group kill cannot reach it. The
ledger's registered pid is the only handle that can.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import threading
import time
from contextlib import asynccontextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import crawl.api as api
from crawl.adapters.browser import BrowserLauncher, chromium_path
from crawl.api import crawl as api_crawl
from crawl.api import crawl_many
from crawl.resources import ResourceLedger
from crawl.schema import CrawlRequest

pytestmark = pytest.mark.skipif(
    chromium_path("patchright") is None or chromium_path("headless-shell") is None,
    reason="patchright and headless-shell are both required",
)

JS_PAGE = b"""<!DOCTYPE html><html><head><title>JS Shell</title></head>
<body><h1>Client-rendered</h1><p id="hook">Loading...</p>
<script>
document.addEventListener('DOMContentLoaded', function(){
  document.getElementById('hook').textContent = 'Rendered by inline JavaScript.';
});
</script></body></html>"""


def _start_server(*, fetch_delay: float = 0.0, hang_from: int = 10**9):
    """JS-shell server. Request 1 answers; requests >= hang_from block."""
    state = {"requests": 0, "hang": threading.Event()}
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            with lock:
                state["requests"] += 1
                number = state["requests"]
            if number == 1 and fetch_delay:
                time.sleep(fetch_delay)
            if number >= hang_from:
                state["hang"].wait(30)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(JS_PAGE)))
            self.end_headers()
            self.wfile.write(JS_PAGE)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def close():
        state["hang"].set()
        server.shutdown()
        server.server_close()

    url = f"http://127.0.0.1:{server.server_address[1]}/js"
    return url, state, close


@pytest.fixture
def js_page():
    url, _state, close = _start_server()
    yield url
    close()


@pytest.fixture
def hanging_js_page():
    # Fetch answers quickly enough that the browser can reach the fixture even
    # under a loaded box; the browser's render request then never answers. The
    # worker still hits its deadline with Chromium alive and mid-page.goto.
    url, state, close = _start_server(fetch_delay=0.5, hang_from=2)
    yield url, state
    close()


def _chrome_pids() -> set[int]:
    """Only browser this repo launched; other box tenants also run Chromium.

    The default engine is chrome-headless-shell; the kernel truncates its comm
    to 15 chars (``chrome-headless``), so it is queried by executable path.
    patchright's binary comm is ``chrome`` and is matched exactly.
    """
    pids: set[int] = set()
    # pgrep -x matches the kernel comm, truncated to 15 chars for
    # chrome-headless-shell, so query that engine by executable path instead.
    queries = (["pgrep", "-x", "chrome"], ["pgrep", "-f", "chrome-headless-shell"])
    for args in queries:
        found = subprocess.run(args, capture_output=True, text=True)
        for pid in found.stdout.split():
            try:
                cmdline = open(f"/proc/{pid}/cmdline", "rb").read()
            except OSError:
                continue
            if b"crawl-browser-" in cmdline:
                pids.add(int(pid))
    return pids


def _live_group_pids(pgid: int) -> list[int]:
    """Live members of pgid; zombies are dead and reaped by someone else."""
    live = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        pid = int(entry)
        try:
            if os.getpgid(pid) != pgid:
                continue
            stat = open(f"/proc/{pid}/stat").read().split(") ", 1)[1]
        except (OSError, IndexError):
            continue
        if stat.split()[0] != "Z":
            live.append(pid)
    return live


def test_crawl_registers_browser_pid_with_ledger(js_page, monkeypatch):
    """Public crawl path: the ledger sees the real Chromium pid."""
    ledger = ResourceLedger("orphan-wire")
    started: list[int] = []
    registered: list[int] = []

    real_start = BrowserLauncher.start

    async def spy_start(launcher):
        await real_start(launcher)
        started.append(launcher.pid)

    monkeypatch.setattr(BrowserLauncher, "start", spy_start)

    real_register = ledger.register_process

    def spy_register(pid):
        assert isinstance(pid, int) and pid > 0, f"not a pid: {pid!r}"
        assert os.getpgid(pid) == pid, "registered pid must be the browser group leader"
        registered.append(pid)
        real_register(pid)

    monkeypatch.setattr(ledger, "register_process", spy_register)

    @asynccontextmanager
    async def injected_scope(_request_id):
        yield ledger

    monkeypatch.setattr(api, "resource_scope", injected_scope)

    req = CrawlRequest(
        schema_version=1,
        url=js_page,
        request_id="orphan-wire",
        allow_local_fixture=True,
        cache_mode="bypass",
    )
    result = asyncio.run(api_crawl(req))

    assert result.status == "ok"
    assert "Rendered by inline JavaScript." in result.fields["text"]
    assert started, "crawl never launched a browser"
    assert registered, "ResourceLedger.register_process never saw the browser pid"
    assert registered == started, f"ledger got {registered}, browser is {started}"


def test_ledger_shutdown_kills_browser_group():
    """A registered Chromium group has no live member after shutdown."""
    ledger = ResourceLedger("orphan-shutdown")
    launcher = BrowserLauncher("patchright")

    async def go():
        await launcher.start()
        pgid = launcher.pid
        ledger.register_process(pgid)

        def shutdown():
            # The ledger's kill path is process-group scoped (os.killpg), so
            # it needs no shared event loop; drive it from a loop-free thread.
            asyncio.run(ledger.shutdown())

        worker = threading.Thread(target=shutdown, daemon=True)
        worker.start()
        worker.join(timeout=10)
        assert not worker.is_alive(), "ledger.shutdown hung"
        # SIGKILL lands on the group at once; sandboxed children take a moment
        # to notice the dead leader, so bound the wait like kill_group's users do.
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and _live_group_pids(pgid):
            time.sleep(0.05)
        assert not _live_group_pids(pgid), (
            f"ledger.shutdown left live group members: {_live_group_pids(pgid)}"
        )
        # start and close must share one loop: playwright's async API pins
        # its objects to the loop that started them.
        await launcher.close()  # idempotent: reaps the leader, cleans the profile

    asyncio.run(go())


def test_worker_timeout_leaves_no_chrome(hanging_js_page):
    """Deadline path: the killed worker must not outlive its Chromium."""
    url, state = hanging_js_page
    before = _chrome_pids()
    req = CrawlRequest(
        schema_version=1,
        url=url,
        request_id="orphan-timeout",
        allow_local_fixture=True,
        cache_mode="bypass",
        deadline_s=12.0,
    )

    result = asyncio.run(crawl_many([req], worker_mode="fresh", max_workers=1))[0]

    assert result.status == "error"
    assert "budget" in result.errors[0], result.errors
    assert state["requests"] >= 2, "browser never reached the fixture, test is vacuous"
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and (_chrome_pids() - before):
        time.sleep(0.1)
    assert not (_chrome_pids() - before), (
        f"worker timeout orphaned chrome: {sorted(_chrome_pids() - before)}"
    )
