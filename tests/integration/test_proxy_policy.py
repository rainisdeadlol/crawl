"""Free proxy policy: explicit opt-in only, no default, no paid service."""
from __future__ import annotations

import asyncio
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from curl_cffi.requests import AsyncSession

from crawl.adapters.proxy import proxy_client_kwargs


def test_unset_proxy_builds_no_client_kwargs(monkeypatch) -> None:
    monkeypatch.delenv("CRAWL_PROXY_URL", raising=False)
    assert proxy_client_kwargs() == {}


def test_explicit_localhost_proxy_builds_curl_kwargs() -> None:
    kwargs = proxy_client_kwargs("http://127.0.0.1:8080")
    assert kwargs == {
        "proxies": {"http": "http://127.0.0.1:8080", "https": "http://127.0.0.1:8080"},
    }

    # The kwargs must be legal for the client they are meant to configure.
    async def build():
        session = AsyncSession(**kwargs)
        await session.close()

    asyncio.run(build())


def test_env_proxy_url_carries_traffic_through_that_proxy(monkeypatch) -> None:
    seen: list[str] = []

    class ProxyHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            seen.append(self.path)
            body = b"proxied"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), ProxyHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        proxy_url = f"http://127.0.0.1:{server.server_address[1]}"
        monkeypatch.setenv("CRAWL_PROXY_URL", proxy_url)
        for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"):
            monkeypatch.delenv(name, raising=False)
            monkeypatch.delenv(name.lower(), raising=False)

        kwargs = proxy_client_kwargs()

        async def fetch():
            client = AsyncSession(**kwargs, timeout=5)
            try:
                return await client.get("http://origin.invalid/article")
            finally:
                await client.close()

        response = asyncio.run(fetch())
    finally:
        server.shutdown()
        server.server_close()
    assert response.status_code == 200
    # The origin is unreachable; only a request through the local proxy can land here.
    assert seen == ["http://origin.invalid/article"]
