"""The JS-shell gate: empty script tags are not render evidence.

Regression shape (fail-on-parent): on the parent commit a thin page
carrying an empty <script></script> launched the browser and the render
counted; here it must extract statically with no browser at all."""

import asyncio
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from crawl.api import crawl
from crawl.pipeline import _looks_like_js_shell
from crawl.schema import CrawlRequest

THIN_EMPTY_SCRIPT = (
    b"<html><head><title>Thin static page</title></head><body>"
    b"<p>The harbor crane lifted a copper kettle onto the shipping manifest "
    b"table. Nine lanterns burned along the pier while the tide pulled at the "
    b"moorings. The archivist catalogued letters from a mill town.</p>"
    b"<script></script><script type='application/json'>{}</script>"
    b"</body></html>"
)
THIN_INLINE_SCRIPT = (
    b"<html><head><title>t</title></head><body><p id='hook'>Loading...</p>"
    b"<script>document.getElementById('hook').textContent = 'built by js';"
    b"</script></body></html>"
)
THIN_EXTERNAL_SCRIPT = (
    b"<html><head><title>t</title></head><body><p>thin static prose</p>"
    b"<script src='/app.js'></script></body></html>"
)


def test_framework_data_marker_with_empty_root_is_evidence():
    # A framework hydration payload plus an empty mount root is a real SPA
    # shell even though the script is data-typed (AnyCrawl autoEngine
    # signals). Before this, __NEXT_DATA__ JSON did not count as evidence
    # and a Next.js shell extracted as an empty page with no render.
    body = (
        b"<html><head><title>t</title></head><body>"
        b'<div id="root"></div>'
        b'<script id="__NEXT_DATA__" type="application/json">{"page":1}</script>'
        b"</body></html>"
    )
    assert _looks_like_js_shell(body, "  \n")


def test_framework_data_marker_with_content_is_not_evidence():
    # Data blocks alone never fire a render: real prose means the static
    # surface is the page (the measured thin-static-pages lesson).
    prose = b"prose " * 300
    body = (
        b"<html><body>"
        b'<script id="__NEXT_DATA__" type="application/json">{"page":1}</script>'
        b"<p>" + prose + b"</p></body></html>"
    )
    assert not _looks_like_js_shell(body, prose.decode())


def test_empty_root_without_framework_marker_is_not_evidence():
    body = (
        b"<html><body><div id=\"root\"></div>"
        b'<script type="application/json">{"a":1}</script></body></html>'
    )
    assert not _looks_like_js_shell(body, "")


def test_thin_page_empty_script_is_not_evidence():
    assert _looks_like_js_shell(
        THIN_EMPTY_SCRIPT, "The harbor crane lifted a copper kettle."
    ) is False


def test_thin_page_inline_code_is_evidence():
    assert _looks_like_js_shell(THIN_INLINE_SCRIPT, "Loading...") is True


def test_thin_page_external_script_is_evidence():
    assert _looks_like_js_shell(THIN_EXTERNAL_SCRIPT, "thin static prose") is True


def test_thick_text_is_never_evidence():
    assert _looks_like_js_shell(THIN_EMPTY_SCRIPT, "x" * 900) is False


def test_end_to_end_thin_empty_script_page_never_launches_browser(
    monkeypatch,
):
    """Through the public crawl(): the browser lane must stay silent."""
    from crawl.adapters import browser

    class _NoBrowser:
        def __getattr__(self, name):
            raise AssertionError(f"browser.{name} must not be touched")

    async def _forbidden(*a, **k):
        raise AssertionError("render_html fired for an empty-script page")

    monkeypatch.setattr(browser, "render_html", _forbidden)
    calls = {"n": 0}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", str(len(THIN_EMPTY_SCRIPT)))
            self.end_headers()
            self.wfile.write(THIN_EMPTY_SCRIPT)
            calls["n"] += 1

        def log_message(self, format, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        request = CrawlRequest(
            schema_version=1,
            url=f"http://127.0.0.1:{server.server_address[1]}/thin",
            request_id="thin-1",
            cache_mode="bypass",
            allow_local_fixture=True,
        )
        result = asyncio.run(crawl(request))
        assert result.status == "ok"
        assert "harbor crane" in str(result.fields.get("text") or "")
        assert not result.fields.get("render_error")
    finally:
        server.shutdown()
        server.server_close()
