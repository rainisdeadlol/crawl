import asyncio
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from crawl.adapters.browser import chromium_path
from crawl.api import crawl as api_crawl
from crawl.schema import CrawlRequest

pytestmark = pytest.mark.skipif(
    chromium_path("headless-shell") is None, reason="headless-shell is not installed"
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
def js_page():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}/js"
    server.shutdown()
    server.server_close()


def test_js_shell_is_rendered(js_page):
    req = CrawlRequest(
        schema_version=1, url=js_page, request_id="js",
        allow_local_fixture=True, cache_mode="bypass",
    )
    result = asyncio.run(api_crawl(req))
    assert result.status == "ok"
    assert "Rendered by inline JavaScript." in result.fields["text"]
    assert any("alpha" in str(row) for table in result.fields["tables"] for row in table["rows"])
