"""Render engines pin the js-fixture contract.

The paired 15-URL gate made headless-shell the default engine; patchright and clearcote
remain explicit opt-in engine options. Each fidelity test renders the
gauntlet's js fixture through the real binary and asserts the same
rendered-HTML contract as test_js_fallback.
"""

from __future__ import annotations

import asyncio
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from crawl.adapters.browser import (
    BrowserError,
    BrowserLauncher,
    chromium_path,
    render_html,
)

JS_PAGE = b"""<!DOCTYPE html><html><head><title>JS Shell</title></head>
<body><h1>Client-rendered</h1><p id="hook">Loading...</p>
<table id="out"><tr><th>Name</th><th>Value</th></tr></table>
<script>
document.addEventListener('DOMContentLoaded', function(){
  document.getElementById('hook').textContent = 'Rendered by inline JavaScript.';
  [['alpha',12],['beta',7]].forEach(function(r){
    var tr=document.createElement('tr');
    tr.innerHTML='<td>'+r[0]+'</td><td>'+r[1]+'</td>';
    document.getElementById('out').appendChild(tr);
  });
});
</script></body></html>"""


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
def js_url():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}/js"
    server.shutdown()
    server.server_close()


def _assert_js_fidelity(html: str) -> None:
    assert "Rendered by inline JavaScript." in html
    assert "alpha" in html and "12" in html
    assert "beta" in html and "7" in html


@pytest.mark.skipif(
    chromium_path("headless-shell") is None, reason="headless-shell is not installed"
)
def test_headless_shell_renders_js_fixture(js_url):
    html = asyncio.run(render_html(js_url, engine="headless-shell", allow_local_fixture=True))
    _assert_js_fidelity(html)


@pytest.mark.skipif(
    chromium_path("clearcote") is None, reason="clearcote is not installed"
)
def test_clearcote_renders_js_fixture(js_url):
    html = asyncio.run(render_html(js_url, engine="clearcote", allow_local_fixture=True))
    _assert_js_fidelity(html)


def test_patchright_opt_in_still_resolves_to_incumbent():
    """headless-shell is the default (see test_default_engine_headless_shell);
    patchright stays a valid explicit opt-in and resolves to the incumbent
    chromium binary, not a candidate build."""
    path = chromium_path("patchright")
    if path is None:
        pytest.skip("chromium is not installed")
    assert "/chromium-" in path and path.endswith("/chrome")
    assert path != chromium_path("headless-shell")


def test_headless_shell_is_headless_only():
    """chrome-headless-shell has no headed build; the gauntlet launches it
    without --headless and it must refuse a headed request."""
    launcher = BrowserLauncher("headless-shell", headless=False)
    with pytest.raises(BrowserError, match="headless-only"):
        asyncio.run(launcher.start())


def test_missing_engine_install_hints(monkeypatch):
    """The not-installed error names the right install path per engine."""
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", "/nonexistent-crawl-pw-root")
    with pytest.raises(BrowserError, match="patchright install chromium"):
        asyncio.run(BrowserLauncher("headless-shell").start())
    monkeypatch.setattr(Path, "home", lambda: Path("/nonexistent-crawl-home"))
    with pytest.raises(BrowserError, match="README"):
        asyncio.run(BrowserLauncher("clearcote").start())
