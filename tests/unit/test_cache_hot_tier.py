"""F.3 in-memory hot tier for DiskCachePort.

Contracts:
1. A verified record read twice is served from the hot tier the second time:
   the underlying diskcache.get runs ONCE (spy).
2. Expiry is still enforced on hot hits: an expired record is dropped even
   when hot.
3. Bodies above the size cap are never hot (memory bound).
4. CRAWL_CACHE_MEM=0 disables the tier entirely: every read touches disk.
5. Hot hits return a deep copy: mutating a returned record can never poison
   the tier (the disk path builds fresh records; the hot path must too).
6. default_cache_port() memoizes per directory (the daemon's warm tier), and
   a close() invalidates the memo: the next construction is a fresh instance.
"""
import os
import time

import pytest

from crawl.adapters.cache import DiskCachePort, default_cache_port
from crawl.schema import FetchRecord


@pytest.fixture
def port(tmp_path):
    return DiskCachePort(tmp_path / "cache")


def _fetch(body: bytes, url: str = "https://example.com/a") -> FetchRecord:
    return FetchRecord(url=url, status=200, body=body, final_url=url)


def _put(port, key, body, **kwargs):
    record = _fetch(body)
    port.put(key, record, **kwargs)
    return record


def test_second_read_served_from_hot_tier(port, monkeypatch):
    _put(port, "k1", b"<html>" + b"x" * 100 + b"</html>")
    first = port.get("k1")
    assert first is not None
    disk_calls = []
    real_get = port._cache.get

    def spy(key):
        disk_calls.append(key)
        return real_get(key)

    monkeypatch.setattr(port._cache, "get", spy)
    second = port.get("k1")
    assert second is not None and second.body == first.body
    assert disk_calls == [], "hot tier must serve the repeat read"


def test_expiry_enforced_on_hot_hits(port):
    _put(port, "k-exp", b"<html>exp</html>", expires_at=time.time() - 1)
    assert port.get("k-exp") is None
    # a record that expires BETWEEN put and get is dropped from hot too
    _put(port, "k-exp2", b"<html>exp2</html>", expires_at=time.time() + 0.05)
    warm = port.get("k-exp2")
    assert warm is not None
    time.sleep(0.06)
    assert port.get("k-exp2") is None


def test_bodies_above_cap_not_hot(port, monkeypatch):
    big = b"<html>" + b"y" * (512 * 1024 + 1) + b"</html>"
    _put(port, "k-big", big)
    assert port.get("k-big") is not None
    disk_calls = []
    real_get = port._cache.get

    def spy(key):
        disk_calls.append(key)
        return real_get(key)

    monkeypatch.setattr(port._cache, "get", spy)
    port.get("k-big")
    assert disk_calls, "oversized bodies must not be served from hot"


def test_kill_switch_disables_hot_tier(port, monkeypatch):
    monkeypatch.setenv("CRAWL_CACHE_MEM", "0")
    _put(port, "k-kill", b"<html>kill switch body</html>")
    assert port.get("k-kill") is not None
    disk_calls = []
    real_get = port._cache.get

    def spy(key):
        disk_calls.append(key)
        return real_get(key)

    monkeypatch.setattr(port._cache, "get", spy)
    port.get("k-kill")
    assert disk_calls, "CRAWL_CACHE_MEM=0 must serve from disk"


def test_hot_hit_returns_a_copy(port):
    _put(port, "k-copy", b"<html>copy me</html>")
    first = port.get_record("k-copy")
    first.fetch.validators["x-injected"] = "poison"
    second = port.get_record("k-copy")
    assert "x-injected" not in second.fetch.validators, "hot tier aliased a record"


def test_default_cache_port_memoizes_per_directory_and_close_invalidates(tmp_path):
    os.environ.pop("CRAWL_CACHE_MEM", None)
    str(tmp_path / "one")
    p1 = default_cache_port()
    p2 = default_cache_port()
    assert p1 is p2, "same directory must return the memoized instance"
    p1.close()
    p3 = default_cache_port()
    assert p3 is not p1, "a closed memo must not be handed out again"
