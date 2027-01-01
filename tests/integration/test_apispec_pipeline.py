"""A fetched OpenAPI/Swagger document ships its GET routes as api_endpoints."""

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from crawl.api import crawl
from crawl.schema import CrawlRequest


@pytest.fixture
def body_server():
    """Loopback HTTP server serving the byte bodies tests register by path."""
    routes: dict[str, bytes] = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = routes.get(self.path)
            if body is None:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    yield routes, base
    server.shutdown()
    server.server_close()


def _crawl(url: str, request_id: str):
    request = CrawlRequest(
        schema_version=1,
        url=url,
        request_id=request_id,
        cache_mode="bypass",
        allow_local_fixture=True,
    )
    return asyncio.run(crawl(request))


SPEC = {
    "openapi": "3.0.1",
    "servers": [{"url": "/v2"}],
    "paths": {
        "/status": {"get": {}},
        "/users/{id}": {"get": {"parameters": [
            {"name": "id", "in": "path", "schema": {"type": "integer"}, "example": 7}]}},
        "/reports": {"post": {}},
    },
}


def test_openapi_document_yields_api_endpoints(body_server):
    routes, base = body_server
    routes["/openapi.json"] = json.dumps(SPEC).encode()

    result = _crawl(f"{base}/openapi.json", "spec-1")

    assert result.status == "ok"
    assert result.fields.get("api_endpoints") == [
        f"{base}/v2/status",
        f"{base}/v2/users/7",
    ]


def test_plain_html_page_yields_no_api_endpoints(body_server):
    routes, base = body_server
    body = "<html><head><title>ok</title></head><body>" + ("<p>plain prose paragraph for the extractor.</p>" * 12) + "</body></html>"
    routes["/page"] = body.encode()

    result = _crawl(f"{base}/page", "spec-2")

    assert result.status == "ok"
    assert result.fields.get("api_endpoints") == []


def test_hostile_spec_fails_the_field_never_the_row(body_server):
    routes, base = body_server
    routes["/bad.json"] = b'{"openapi": "3.0.1", "paths": [}'

    result = _crawl(f"{base}/bad.json", "spec-3")

    assert result.status == "ok"
    assert result.fields.get("api_endpoints") == []
