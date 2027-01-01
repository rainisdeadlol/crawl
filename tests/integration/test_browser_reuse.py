"""Browser reuse: one launcher per worker, reused across renders."""
import asyncio
import os
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from crawl.adapters.browser import chromium_path
from crawl.api import crawl_many
from crawl.schema import CrawlRequest

pytestmark = pytest.mark.skipif(
    chromium_path("headless-shell") is None, reason="headless-shell is not installed"
)

JS_PAGE = b"""<!DOCTYPE html><html><head><title>Shell N</title></head>
<body><p id="hook">Loading...</p>
<script>document.getElementById('hook').textContent =
'Rendered by inline JavaScript. Account figures are live and current today.';</script>
</body></html>"""
# The injected text must clear policy._TEXT_FLOOR (40 chars) or the crawl
# honestly errors with "unusable content" after a successful render.


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(JS_PAGE)))
        self.end_headers()
        self.wfile.write(JS_PAGE)

    def log_message(self, format, *args):
        pass


@pytest.fixture
def two_shell_urls():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    yield [f"{base}/s1", f"{base}/s2"]
    server.shutdown()
    server.server_close()


def _repo_chrome_pids() -> set[int]:
    """Main browser processes this repo launched, one per launcher.

    The launcher starts the browser with start_new_session=True, so the process
    it owns is its own session leader; renderer/GPU children share the group
    but are not leaders. Profile dir crawl-browser-* keeps other box tenants
    out. Same family of probe as test_browser_orphan._chrome_pids.
    """
    pids: set[int] = set()
    # pgrep -x matches the kernel comm, truncated to 15 chars for
    # chrome-headless-shell, so query that engine by executable path instead.
    queries = (["pgrep", "-x", "chrome"], ["pgrep", "-f", "chrome-headless-shell"])
    for args in queries:
        found = subprocess.run(args, capture_output=True, text=True)
        for text in found.stdout.split():
            try:
                pid = int(text)
                cmdline = open(f"/proc/{pid}/cmdline", "rb").read()
            except (OSError, ValueError):
                continue
            if b"crawl-browser-" not in cmdline:
                continue
            try:
                if os.getpgid(pid) != pid:
                    continue
            except OSError:
                continue
            pids.add(pid)
    return pids


def test_two_renders_in_one_worker_launch_one_browser(two_shell_urls):
    # No monkeypatch: the pool uses the forkserver start method, so a patched
    # class in the parent never reaches the worker. Sampling real Chromium
    # pids measures the acceptance directly, on any start method.
    before = _repo_chrome_pids()
    profiles_before = set(Path(tempfile.gettempdir()).glob("crawl-browser-*"))
    profiles_seen: set[Path] = set()
    seen: set[int] = set()
    stop = threading.Event()

    def sample():
        while not stop.is_set():
            seen.update(_repo_chrome_pids() - before)
            profiles_seen.update(Path(tempfile.gettempdir()).glob("crawl-browser-*"))
            stop.wait(0.01)

    sampler = threading.Thread(target=sample, daemon=True)
    sampler.start()
    try:
        requests = [
            CrawlRequest(
                schema_version=1, url=u, request_id=f"reuse-{i}",
                allow_local_fixture=True, cache_mode="bypass",
            )
            for i, u in enumerate(two_shell_urls)
        ]
        results = asyncio.run(
            crawl_many(requests, worker_mode="persistent", max_workers=1)
        )
    finally:
        stop.set()
        sampler.join(timeout=5)

    assert all(r.status == "ok" for r in results), [
        (r.status, r.errors) for r in results
    ]
    assert all("Rendered by inline JavaScript." in r.fields["text"] for r in results)
    # red before the fix: each render launches its own Chromium (seen == 2)
    assert len(seen) == 1, f"{len(seen)} chromium processes for 2 renders: {sorted(seen)}"
    # The launcher closes asynchronously: under load the pids outlive the
    # batch by a moment, so poll for the teardown instead of racing it.
    deadline = time.time() + 8
    while time.time() < deadline and (_repo_chrome_pids() - before):
        time.sleep(0.1)
    assert not (_repo_chrome_pids() - before), "chromium leaked after the batch"
    # A profile dir must have existed during the batch or the cleanup check
    # below would pass vacuously (glob seeing nothing in either snapshot).
    assert profiles_seen - profiles_before, "no browser profile dir appeared"
    leaked_profiles = (
        set(Path(tempfile.gettempdir()).glob("crawl-browser-*")) - profiles_before
    )
    assert not leaked_profiles, f"holder did not close its launcher: {sorted(leaked_profiles)}"
