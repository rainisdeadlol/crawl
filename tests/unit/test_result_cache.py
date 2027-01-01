"""Result-level cache: deterministic replay of an extraction row.

The fetch cache replays bytes; the result cache replays the extraction so a
repeat crawl pays neither parsing nor render again. Key = body hash + deadline
+ query + final URL, so any byte or shape change is a miss.
"""
from __future__ import annotations

import asyncio
import hashlib

from crawl.adapters.cache import DiskCachePort, ResultRecord
from crawl.pipeline import run
from crawl.resources import resource_scope
from crawl.schema import CrawlRequest
from crawl.state import CrawlContext


def _port(tmp_path):
    return DiskCachePort(tmp_path / "cache")


def _request(url, request_id="req-1", **kw):
    return CrawlRequest(
        schema_version=1, url=url, request_id=request_id,
        allow_local_fixture=True, **kw,
    )


def _run(req, cache_port):
    async def go():
        async with resource_scope(req.request_id) as scope:
            return await run(
                req, CrawlContext(request_id=req.request_id), scope,
                cache_port=cache_port,
            )
    return asyncio.run(go())


def test_result_roundtrip_and_key_isolation(tmp_path):
    port = _port(tmp_path)
    port.put_result("k1", status="ok", fields={"text": "hello"}, errors=[])
    row = port.get_result("k1")
    assert row == {"status": "ok", "fields": {"text": "hello"}, "errors": []}
    assert port.get_result("k2") is None


def test_corrupt_result_row_misses(tmp_path):
    port = _port(tmp_path)
    port._cache.set("k1", {"status": "ok"})  # foreign shape, not ResultRecord
    assert port.get_result("k1") is None


def test_second_crawl_replays_result(tmp_path, local_page):
    port = _port(tmp_path)
    first = _run(_request(local_page), port)
    second = _run(_request(local_page, request_id="req-2"), port)
    # The cold/warm equivalence contract: repeated calls ship identical fields.
    assert first.fields == second.fields
    assert second.status == "ok"


class _SpyCache(DiskCachePort):
    def __init__(self, directory):
        super().__init__(directory)
        self.result_puts = 0
        self.result_gets = 0

    def get_result(self, key):
        if not key.startswith("index:"):
            self.result_gets += 1
        return super().get_result(key)

    def put_result(self, key, *, status, fields, errors):
        if not key.startswith("index:"):
            self.result_puts += 1
        super().put_result(key, status=status, fields=fields, errors=errors)


def test_bypass_never_touches_result_store(tmp_path, local_page):
    port = _SpyCache(tmp_path / "cache")
    _run(_request(local_page, cache_mode="bypass"), port)
    _run(_request(local_page, cache_mode="bypass", request_id="req-2"), port)
    assert port.result_gets == 0
    assert port.result_puts == 0


def test_read_write_replays_through_the_store(tmp_path, local_page):
    port = _SpyCache(tmp_path / "cache")
    _run(_request(local_page), port)
    _run(_request(local_page, request_id="req-2"), port)
    assert port.result_puts == 1
    assert port.result_gets == 2


def test_error_results_are_never_stored(tmp_path):
    port = _SpyCache(tmp_path / "cache")
    dead = "http://127.0.0.1:9/closed"
    result = _run(_request(dead), port)
    assert result.status == "error"
    assert port.result_puts == 0


def test_index_roundtrip(tmp_path):
    port = _port(tmp_path)
    url = "http://example.test/p"
    assert port.index_get(url) is None
    port.index_put(url, "a" * 64)
    row = port.index_get(url)
    assert row is not None
    assert row["body_hash"] == "a" * 64
    assert isinstance(row["ts"], float)


def test_corrupt_index_row_is_a_miss(tmp_path):
    port = _port(tmp_path)
    url = "http://example.test/p"
    # Foreign row shape: untrusted bytes, get_result drops it.
    port._cache.set(f"index:{url}", {"body_hash": 1})
    assert port.index_get(url) is None
    # Right row type, wrong field types.
    port.put_result(
        f"index:{url}", status="ok",
        fields={"body_hash": 5, "ts": "yesterday"}, errors=[],
    )
    assert port.index_get(url) is None
    # A body hash that is not a sha256 hex digest is corrupt too.
    port.put_result(
        f"index:{url}", status="ok",
        fields={"body_hash": "z" * 64, "ts": 1.0}, errors=[],
    )
    assert port.index_get(url) is None
    # Valid body hash, wrong ts type: the timestamp check rejects it too.
    port.put_result(
        f"index:{url}", status="ok",
        fields={"body_hash": "a" * 64, "ts": "yesterday"}, errors=[],
    )
    assert port.index_get(url) is None


def test_legacy_result_row_is_dropped(tmp_path):
    port = _port(tmp_path)
    # A row written before change detection: schema 1, no changed/changes
    # meta. It must miss so the crawl rewrites it in the new shape.
    key = "legacy"
    port._cache.set(
        key,
        ResultRecord(
            schema_version=1,
            status="ok",
            fields={"title": "old"},
            errors=[],
            key_hash=hashlib.sha256(key.encode("utf-8")).hexdigest(),
        ),
    )
    assert port.get_result(key) is None
