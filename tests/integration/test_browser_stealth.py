"""The render lane's stealth surface, measured through render_html.

A local origin serves the detector page plus an image; the assertions are
the checks a bot wall gets for free, and the image request must never reach
the server (the render exists for the DOM, not the pixels).
"""
import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from crawl.adapters.browser import chromium_path, render_html

pytestmark = pytest.mark.skipif(
    chromium_path("patchright") is None, reason="patchright chromium is not installed"
)

DETECTOR = """<!doctype html><html><body>
<img src="/pixel.png" alt="pixel">
<div id="report"></div>
<script>
const out = {};
out.webdriver = navigator.webdriver;
out.headlessUA = /HeadlessChrome/.test(navigator.userAgent);
out.plugins = navigator.plugins.length;
out.chrome = typeof window.chrome !== "undefined";
out.notification = typeof Notification !== "undefined" ? Notification.permission : "missing";
out.chromeHeight = window.outerHeight - window.innerHeight;
try {
  const gl = document.createElement("canvas").getContext("webgl");
  const ext = gl && gl.getExtension("WEBGL_debug_renderer_info");
  out.webgl = ext ? gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) : "no-ext";
} catch (e) { out.webgl = "err"; }
document.getElementById("report").textContent = "DETECTOR:" + JSON.stringify(out);
</script></body></html>"""

PIXEL = b"\x89PNG\r\n\x1a\n"
hits = []


class _Origin(BaseHTTPRequestHandler):
    def do_GET(self):
        hits.append(self.path)
        if self.path.startswith("/pixel"):
            body, ctype = PIXEL, "image/png"
        else:
            body, ctype = DETECTOR.encode(), "text/html; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


@pytest.fixture
def origin():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Origin)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()


def test_render_lane_leaves_no_automation_tells(origin):
    hits.clear()
    html = asyncio.run(render_html(origin + "/detector.html", allow_local_fixture=True))
    report = json.loads(html.split("DETECTOR:", 1)[-1].split("</div>", 1)[0])

    assert report["webdriver"] is False
    assert report["headlessUA"] is False
    assert report["plugins"] > 0
    assert report["chrome"] is True
    assert report["notification"] == "default"
    assert report["chromeHeight"] > 0
    assert "SwiftShader" not in report["webgl"]
    # The DOM keeps the element; the request never reaches the origin.
    assert "<img" in html
    assert not any(path.startswith("/pixel") for path in hits), hits
