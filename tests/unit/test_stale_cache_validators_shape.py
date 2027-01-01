"""Stale fetch-cache rows must miss, not crash, when they predate a slot.

A ``FetchRecord`` row pickled before the ``validators`` slot existed passes
every check ``DiskCachePort.get_record`` makes: it is a ``CacheRecord``, its
schema version matches, it is unexpired, and its content hash matches the
body. But unpickling never initializes a slot the pickle does not carry, so
``record.validators`` raises ``AttributeError`` at the pipeline's index
bookkeeping. The cache boundary verifies the row shape; a row it cannot read
is dropped and the crawl re-fetches.
"""
from __future__ import annotations

import pickle
from contextlib import contextmanager

from crawl.adapters.cache import CacheRecord, DiskCachePort, _hash
from crawl.schema import FetchRecord

URL = "https://example.test/page"
BODY = b"<html><head><title>Cached</title></head><body>cached</body></html>"


def _record(*, validators: dict[str, str] | None = None) -> FetchRecord:
    if validators is None:
        return FetchRecord(url=URL, status=200, body=BODY, final_url=URL)
    return FetchRecord(
        url=URL, status=200, body=BODY, final_url=URL, validators=validators
    )


@contextmanager
def _legacy_fetch_shape():
    """Report FetchRecord's state as code before the validators slot did."""
    original = FetchRecord.__getstate__
    FetchRecord.__getstate__ = lambda self: original(self)[:5]
    try:
        yield
    finally:
        FetchRecord.__getstate__ = original


def _store_stale(port: DiskCachePort, key: str = URL) -> None:
    row = CacheRecord(
        schema_version=1,
        fetch=FetchRecord(url=URL, status=200, body=BODY, final_url=URL),
        content_hash=_hash(BODY),
    )
    # diskcache pickles on set, so the class must report the legacy shape
    # for the whole write; the resulting bytes match what old code stored.
    with _legacy_fetch_shape():
        port._cache.set(key, row)


def _corrupt(_stream):
    raise pickle.UnpicklingError("corrupt cache row")


def test_stale_row_missing_validators_slot_is_a_miss(tmp_path):
    port = DiskCachePort(tmp_path / "cache")
    _store_stale(port)

    # The fixture is honest: the stored fetch really lacks the slot.
    stored = port._cache.get(URL)
    assert isinstance(stored, CacheRecord)
    assert not hasattr(stored.fetch, "validators")

    # The read must neither raise nor hand the row to the pipeline.
    assert port.get_record(URL) is None
    assert port.get(URL) is None
    # A dropped row stays dropped; the crawl rewrites it on the next put.
    assert URL not in port._cache
    port.close()


def test_corrupt_pickle_is_a_miss(tmp_path, monkeypatch):
    port = DiskCachePort(tmp_path / "cache")
    record = _record()
    port.put(URL, record)

    monkeypatch.setattr("pickle.load", _corrupt)
    assert port.get_record(URL) is None
    assert port.get(URL) is None


def test_valid_row_is_served_unchanged(tmp_path):
    port = DiskCachePort(tmp_path / "cache")
    record = _record(validators={"etag": '"v1"'})
    port.put(
        URL,
        record,
        validators=record.validators,
        provenance={"lane": "http", "request_id": "req-1"},
    )

    row = port.get_record(URL)
    assert row is not None
    assert row.fetch == record
    assert row.fetch.validators == {"etag": '"v1"'}
    assert row.validators == {"etag": '"v1"'}
    assert row.provenance == {"lane": "http", "request_id": "req-1"}
    assert row.content_hash == _hash(BODY)
    assert port.get(URL) == record
    port.close()
