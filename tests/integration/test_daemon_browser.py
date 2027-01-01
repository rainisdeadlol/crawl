"""O13 daemon-held browser: one launcher per daemon process, reused across
requests, with proven cross-crawl isolation and dead-browser recovery.

Three contracts (final-war plan Wave B / B.2 + B.4):
1. With CRAWL_BROWSER_DAEMON=1, two sequential single-URL daemon requests
   launch exactly ONE chromium (pid census, the test_browser_reuse method).
2. A browser killed between crawls is detected and relaunched: the next
   request succeeds on a fresh launcher.
3. Cross-crawl isolation: a crawl that sets cookies + localStorage leaves
   NOTHING in the next crawl's context (fresh context per render is the
   mechanism; these tests pin it against regressions and against the
   shared-profile HTTP disk cache leaking a stale body).

All skip cleanly when headless-shell is not installed (the render extra).
"""
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from crawl.adapters.browser import BrowserHolder, chromium_path

pytestmark = pytest.mark.skipif(
    chromium_path("headless-shell") is None, reason="headless-shell is not installed"
)

CRAWL_ARGS = ["--allow-local-fixture", "--cache-mode", "bypass"]
SEED_COOKIE = "c13seed=abc123"
SEED_LS = "seedvalue-xyz"

JS_PAGE = b"""<!DOCTYPE html><html><head><title>Shell N</title></head>
<body><p id="hook">Loading...</p>
<script>document.getElementById('hook').textContent =
'Rendered by inline JavaScript. Account figures are live and current today.';</script>
</body></html>"""

SEED_PAGE = b"""<!DOCTYPE html><html><head><title>Seed</title></head>
<body><p id="hook">Loading...</p>
<script>document.cookie = 'c13seed=abc123; path=/';
localStorage.setItem('k', 'seedvalue-xyz');
document.getElementById('hook').textContent =
'Seed page rendered by JavaScript. Persistent identity markers are now set here.';</script>
</body></html>"""

READ_PAGE = b"""<!DOCTYPE html><html><head><title>Read</title></head>
<body><p id="hook">Loading...</p>
<script>document.getElementById('hook').textContent =
'Read page. cookie=' + (document.cookie || 'none') +
' ls=' + (localStorage.getItem('k') || 'none') +
' plus enough trailing prose to clear every extraction floor.';</script>
</body></html>"""


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        pages = {"/s": JS_PAGE, "/seed": SEED_PAGE, "/read": READ_PAGE}
        body = pages.get(self.path, JS_PAGE)
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        if self.path == "/seed":
            self.send_header("Set-Cookie", SEED_COOKIE)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


@pytest.fixture
def fixture_base():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def _repo_chrome_pids() -> set[int]:
    """Same census family as test_browser_reuse: repo-launched leaders only."""
    pids: set[int] = set()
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


def _serve(tmp_path, env_extra):
    sock_path = str(tmp_path / "bdaemon.sock")
    env = os.environ | {"CRAWL_BROWSER_DAEMON": "1", **env_extra}
    proc = subprocess.Popen(
        [sys.executable, "-m", "crawl", "serve", "--socket", sock_path],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )
    import time as _t

    deadline = _t.time() + 15
    while _t.time() < deadline:
        if os.path.exists(sock_path):
            break
        if proc.poll() is not None:
            raise AssertionError(f"serve exited early: {proc.stderr.read()!r}")
        _t.sleep(0.05)
    else:
        proc.kill()
        raise AssertionError("serve never opened its socket")
    return proc, sock_path


def test_o13_two_daemon_requests_launch_one_browser(tmp_path, fixture_base):
    from crawl import daemon as crawl_daemon

    proc, sock_path = _serve(tmp_path, {})
    before = _repo_chrome_pids()
    seen: set[int] = set()
    stop = threading.Event()

    def sample():
        while not stop.is_set():
            seen.update(_repo_chrome_pids() - before)
            stop.wait(0.01)

    sampler = threading.Thread(target=sample, daemon=True)
    sampler.start()
    try:
        for i in range(2):
            reply = crawl_daemon.request(
                sock_path,
                {"op": "main", "argv": [f"{fixture_base}/s", *CRAWL_ARGS]},
            )
            assert reply is not None and reply["ok"], reply
            assert reply["rc"] == 0, reply
            assert any("Rendered by inline JavaScript." in line for line in reply["lines"]), reply
    finally:
        stop.set()
        sampler.join(timeout=5)
        proc.terminate()
        proc.wait(timeout=10)
    assert len(seen) == 1, (
        f"CRAWL_BROWSER_DAEMON=1 launched {len(seen)} chromium processes "
        f"for 2 daemon requests: {sorted(seen)}"
    )


def test_holder_recovers_after_browser_death():
    holder = BrowserHolder()

    async def scenario():
        launcher1 = await holder.get()
        assert launcher1.alive
        launcher1.kill()  # the crash-recovery drill: the browser dies mid-daemon
        assert not launcher1.alive
        launcher2 = await holder.get()
        assert launcher2 is not launcher1
        assert launcher2.alive
        await launcher2.close()

    holder.run(scenario())
    holder.close()


def test_cross_crawl_isolation_no_cookies_storage_or_stale_cache(tmp_path, fixture_base):
    """B.4: persistent process lifetime must not imply persistent identity."""
    from crawl.adapters.browser import render_html

    holder = BrowserHolder()

    async def scenario():
        launcher = await holder.get()
        seeded = await render_html(
            f"{fixture_base}/seed", allow_local_fixture=True, launcher=launcher
        )
        assert "Seed page rendered" in seeded
        read1 = await render_html(
            f"{fixture_base}/read", allow_local_fixture=True, launcher=launcher
        )
        # A THIRD render after the read: same-process, fresh contexts each time.
        read2 = await render_html(
            f"{fixture_base}/read", allow_local_fixture=True, launcher=launcher
        )
        return seeded, read1, read2

    try:
        _, read1, read2 = holder.run(scenario())
    finally:
        holder.close()
    for name, body in (("read1", read1), ("read2", read2)):
        assert "abc123" not in body, f"{name}: cookie leaked across crawls"
        assert SEED_LS not in body, f"{name}: localStorage leaked across crawls"
        assert "cookie=none" in body, f"{name}: context not fresh: {body[:200]}"
