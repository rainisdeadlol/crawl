"""zstd body compression in DiskCachePort: invisible on replay, kill-switchable."""

from __future__ import annotations

import random
from dataclasses import replace

from crawl.adapters.cache import (
    _ZSTD_MAGIC,
    CacheRecord,
    DiskCachePort,
    _hash,
)
from crawl.schema import FetchRecord

URL = "https://example.test/article"


def _page(seed: int, *, size: int = 180_000) -> bytes:
    """Repetitive HTML: the shape a trained dictionary exists for."""
    nav = b'<nav class="site-nav">' + b'<a href="/item">Item</a>' * 40 + b"</nav>"
    text = f"<p>paragraph body {seed} with real words and markup</p>".encode() * 24
    parts = [
        f"<!doctype html><html><head><title>Page {seed}</title></head><body>".encode(),
        nav,
    ]
    while sum(map(len, parts)) < size:
        parts.extend((b"<article><h2>Heading</h2>", text, b"</article>", nav))
    parts.append(b"</body></html>")
    return b"".join(parts)


def _record(body: bytes) -> FetchRecord:
    return FetchRecord(url=URL, status=200, body=body, final_url=URL, validators={"etag": '"v1"'})


def _raw_row(port: DiskCachePort, key: str) -> CacheRecord:
    row = port._cache.get(key)
    assert isinstance(row, CacheRecord)
    return row


def test_replay_is_byte_identical_and_hash_covers_raw_body(tmp_path):
    body = _page(1)
    port = DiskCachePort(tmp_path / "cache")
    port.put(URL, _record(body))

    row = _raw_row(port, URL)
    assert row.content_hash == _hash(body)
    assert row.fetch.body != body
    assert row.fetch.body.startswith(_ZSTD_MAGIC)

    replayed = port.get_record(URL)
    assert replayed is not None
    assert replayed.fetch == _record(body)
    assert port.get(URL) == _record(body)

    port.close()
    reopened = DiskCachePort(tmp_path / "cache")
    assert reopened.get(URL) == _record(body)
    reopened.close()


def test_kill_switch_stores_uncompressed_bodies(tmp_path, monkeypatch):
    monkeypatch.setenv("CRAWL_CACHE_ZSTD", "0")
    body = _page(2)
    port = DiskCachePort(tmp_path / "cache")
    port.put(URL, _record(body))

    row = _raw_row(port, URL)
    assert row.fetch.body == body
    assert row.content_hash == _hash(body)
    assert port.get(URL) == _record(body)
    port.close()


def test_kill_switch_is_put_only_so_compressed_rows_still_replay(tmp_path, monkeypatch):
    body = _page(3)
    port = DiskCachePort(tmp_path / "cache")
    port.put(URL, _record(body))
    assert _raw_row(port, URL).fetch.body.startswith(_ZSTD_MAGIC)

    monkeypatch.setenv("CRAWL_CACHE_ZSTD", "0")
    assert port.get(URL) == _record(body)
    # A put with the switch off replaces the row with raw bytes.
    port.put(URL, _record(body))
    assert _raw_row(port, URL).fetch.body == body
    port.close()


def test_uncompressed_rows_replay_with_compression_enabled(tmp_path, monkeypatch):
    monkeypatch.setenv("CRAWL_CACHE_ZSTD", "0")
    body = _page(4)
    port = DiskCachePort(tmp_path / "cache")
    port.put(URL, _record(body))

    monkeypatch.setenv("CRAWL_CACHE_ZSTD", "1")
    assert port.get(URL) == _record(body)
    port.close()


def test_corrupt_compressed_row_is_a_miss_and_is_dropped(tmp_path, caplog):
    body = _page(5)
    port = DiskCachePort(tmp_path / "cache")
    port.put(URL, _record(body))

    row = _raw_row(port, URL)
    packed = row.fetch.body
    damaged = packed[:-1] + bytes([packed[-1] ^ 0xFF])
    port._cache.set(URL, replace(row, fetch=replace(row.fetch, body=damaged)))

    assert port.get(URL) is None
    assert URL not in port._cache
    assert "content hash mismatch" in caplog.text
    port.close()


def test_incompressible_body_is_stored_raw(tmp_path):
    body = random.Random(7).randbytes(80_000)
    port = DiskCachePort(tmp_path / "cache")
    port.put(URL, _record(body))

    assert _raw_row(port, URL).fetch.body == body
    assert port.get(URL) == _record(body)
    port.close()


def test_body_that_is_not_bytes_is_a_miss(tmp_path, caplog):
    port = DiskCachePort(tmp_path / "cache")
    record = _record(b"real body")
    row = CacheRecord(
        schema_version=1,
        fetch=record,
        content_hash=_hash(b"real body"),
    )
    port._cache.set(URL, replace(row, fetch=replace(record, body="not bytes")))

    assert port.get(URL) is None
    assert URL not in port._cache
    assert "body is not bytes" in caplog.text
    port.close()

