"""Integration gates for the HTTP fetch and disk cache adapters.

Local fixtures only: every server binds 127.0.0.1 on an ephemeral port.
No external internet.
"""

import asyncio
import contextlib
import gzip
import hashlib
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import diskcache
import pytest

import crawl.adapters.cache as cache_module
from crawl.adapters.cache import (
    CACHE_SCHEMA_VERSION,
    CacheRecord,
    DiskCachePort,
)
from crawl.adapters.http import HttpFetchPort
from crawl.ports import CachePort, FetchPort, FetchRecord, PortError

_BODY = b"x" * 4096
_GZIP_BODY = b"<p>" + b"a" * 2000 + b"</p>"
_COMPRESSED = gzip.compress(_GZIP_BODY)


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass


class _FixtureServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        # Cap and timeout tests close sockets early; the server sees
        # BrokenPipeError, which is expected and not a test failure.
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


def _url(server, path="/"):
    return f"http://127.0.0.1:{server.server_address[1]}{path}"


def test_http_adapter_respects_caps():
    class _LengthOversized(_Handler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", str(len(_BODY)))
            self.end_headers()
            self.wfile.write(_BODY)

    class _NoLength(_Handler):
        # HTTP/1.0 close-delimited body, no Content-Length to pre-check.
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(_BODY)

    with _running(_LengthOversized) as server:
        port = HttpFetchPort(allow_local_fixture=True, timeout=2, max_bytes=1024)
        assert isinstance(port, FetchPort)
        # Content-Length only bounds the prefix; it no longer rejects HTML.
        record = asyncio.run(port.fetch(_url(server)))
        assert record.body == _BODY[:1024]
        assert record.truncated is True

    with _running(_NoLength) as server:
        url = _url(server)
        strict = HttpFetchPort(allow_local_fixture=True, timeout=2, max_bytes=1024)
        record = asyncio.run(strict.fetch(url))
        assert record.body == _BODY[:1024]
        assert record.truncated is True
        # The same body passes when the cap has room, so the guard is a cap
        # and not a blanket rejection.
        roomy = HttpFetchPort(allow_local_fixture=True, timeout=2, max_bytes=8192)
        record = asyncio.run(roomy.fetch(url))
        assert record.status == 200
        assert record.body == _BODY
        assert record.truncated is False


def test_http_adapter_applies_decompression_cap():
    class _GzipPage(_Handler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Length", str(len(_COMPRESSED)))
            self.end_headers()
            self.wfile.write(_COMPRESSED)

    with _running(_GzipPage) as server:
        url = _url(server)
        capped = HttpFetchPort(allow_local_fixture=True, timeout=2, max_decompressed=256)
        record = asyncio.run(capped.fetch(url))
        assert record.body == _GZIP_BODY[:256]
        assert record.truncated is True
        roomy = HttpFetchPort(allow_local_fixture=True, timeout=2, max_decompressed=8192)
        record = asyncio.run(roomy.fetch(url))
        assert record.status == 200
        assert record.body == _GZIP_BODY
        assert record.truncated is False


def test_redirect_to_loopback_rejected_without_fixture_flag(monkeypatch):
    # curl_cffi resolves DNS in curl, so the guard is exercised by injecting a
    # fake client at the transport boundary rather than patching
    # socket.getaddrinfo.
    calls = []
    seed = "http://fixture.test/"
    target = "http://127.0.0.1:9/private"

    class _Pool:
        """Serves the one fake client for every checkout."""

        def __init__(self, client):
            self._client = client

        @contextlib.asynccontextmanager
        async def session(self):
            yield self._client

    class _Resp:
        def __init__(self, status, location=None, url=seed):
            self.status_code = status
            self.url = url
            self.headers = {"Location": location} if location else {}

        async def aiter_content(self):
            yield b"ok"

        async def aclose(self):
            return None

    class _Client:
        async def get(self, url, headers=None, **kwargs):
            calls.append(url)
            if url == seed:
                return _Resp(302, location=target)
            return _Resp(200, url=target)

    strict = HttpFetchPort(timeout=2)
    monkeypatch.setattr(strict, "_pool", _Pool(_Client()))
    with pytest.raises(PortError):
        asyncio.run(strict.fetch(seed))
    assert calls == [seed], calls

    calls.clear()
    relaxed = HttpFetchPort(allow_local_fixture=True, timeout=2)
    monkeypatch.setattr(relaxed, "_pool", _Pool(_Client()))
    record = asyncio.run(relaxed.fetch(seed))
    assert record.status == 200
    assert record.final_url == target
    assert calls == [seed, target], calls


def test_http_adapter_timeout_is_typed():
    class _Hangs(_Handler):
        def do_GET(self):
            time.sleep(2)
            body = b"late"
            try:
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except OSError:
                pass  # the client already timed out and closed the socket

    with _running(_Hangs) as server:
        # rnet timeouts are whole seconds; hang past the 1s budget.
        port = HttpFetchPort(allow_local_fixture=True, timeout=1, max_delay_s=0.0)
        with pytest.raises(PortError):
            asyncio.run(port.fetch(_url(server)))


def test_fetch_sends_browser_grade_headers():
    seen = {}

    class _Echo(_Handler):
        def do_GET(self):
            seen["ua"] = self.headers.get("User-Agent", "")
            body = b"<html><body>ok</body></html>"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with _running(_Echo) as server:
        port = HttpFetchPort(allow_local_fixture=True, timeout=5)
        record = asyncio.run(port.fetch(_url(server)))
        assert record.status == 200
    # The point of the rnet transport: a real browser fingerprint, not a bot UA.
    assert "Chrome" in seen["ua"], seen["ua"]
    assert "crawl" not in seen["ua"]


def test_replay_keeps_provenance(tmp_path):
    record = FetchRecord(
        url="https://example.test/a",
        status=200,
        body=b"<p>cached</p>",
        final_url="https://example.test/a",
    )
    validators = {"etag": '"v1"', "last-modified": "Wed, 01 Jan 2025 00:00:00 GMT"}
    provenance = {"lane": "http", "truncated": True}
    directory = tmp_path / "cache"

    cache = DiskCachePort(directory)
    assert isinstance(cache, CachePort)
    cache.put("https://example.test/a", record, validators=validators, provenance=provenance)

    replayed = cache.get_record("https://example.test/a")
    assert isinstance(replayed, CacheRecord)
    assert replayed.schema_version == 1
    assert replayed.fetch == record
    assert replayed.content_hash == hashlib.sha256(record.body).hexdigest()
    assert replayed.validators == validators
    assert replayed.provenance == provenance
    assert replayed.expires_at is None
    assert cache.get("https://example.test/a") == record

    # An expired row is a miss, not a stale replay.
    cache.put("https://example.test/stale", record, expires_at=time.time() - 1)
    assert cache.get("https://example.test/stale") is None

    # A row whose body no longer matches its hash is dropped, not replayed.
    cache._cache["https://example.test/tampered"] = CacheRecord(
        schema_version=CACHE_SCHEMA_VERSION,
        fetch=record,
        content_hash="0" * 64,
    )
    assert cache.get("https://example.test/tampered") is None

    # Closing releases the store without losing the row; a fresh instance
    # over the same directory replays it identically.
    cache.close()
    reopened = DiskCachePort(directory)
    assert reopened.get_record("https://example.test/a") == replayed
    reopened.close()


def test_validator_change_causes_refetch(tmp_path):
    state = {"etag": '"v1"'}

    class _Page(_Handler):
        def do_GET(self):
            body = state["etag"].encode()
            self.send_response(200)
            self.send_header("ETag", state["etag"])
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with _running(_Page) as server:
        url = _url(server)
        port = HttpFetchPort(allow_local_fixture=True, timeout=2)
        cache = DiskCachePort(tmp_path / "cache")

        async def cycle():
            first = await port.fetch(url)
            cache.put(url, first, validators={"etag": state["etag"]})
            replayed = cache.get_record(url)
            assert replayed is not None
            state["etag"] = '"v2"'
            # The caller refetches and overwrites the row with the new validator.
            second = await port.fetch(url)
            cache.put(url, second, validators={"etag": state["etag"]})
            return cache.get(url)

        cached = asyncio.run(cycle())
        assert cached is not None
        assert cached.body == b'"v2"'
        assert cache.get_record(url).validators == {"etag": state["etag"]}

    # No ambient cache instance at module scope.
    assert not any(isinstance(v, diskcache.Cache) for v in vars(cache_module).values())
