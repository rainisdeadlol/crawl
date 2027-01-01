"""Disk cache adapter behind ``ports.CachePort``.

diskcache owns persistence; this module owns the replay contract. Every row is
a ``CacheRecord`` carrying the fetched record, its content hash, HTTP
validators, caller provenance, schema version and expiry. ``get`` verifies
schema, expiry and hash before handing a record back, so a corrupt or stale
row is a miss instead of a bad replay.

diskcache pickles rows; the directory is local and writable by this process
only, so row bytes are trusted at the level of the source tree. Validators are
supplied by the caller at put time, ``FetchRecord`` carries no headers.

Bodies are zstd-compressed on put when that makes them smaller, using a trained
dictionary stored as ``zstd.dict`` beside the cache. The content hash is always
taken over the raw body and checked before any decompression, so replay is
byte-identical and a row that will not decompress is a miss, not a bad replay.
Set ``CRAWL_CACHE_ZSTD=0`` to store raw bodies; the switch affects puts only,
so already-stored rows still replay.
"""

from __future__ import annotations

try:
    import compression.zstd as zstd  # Python 3.14+: PEP 784 stdlib module
except ImportError:  # Python < 3.14: zstandard exposes the same call shapes
    import types

    import zstandard as _zstandard

    class ZstdDict:
        """zstandard dictionary in the stdlib ZstdDict constructor shape."""

        __slots__ = ("_native",)

        def __init__(self, content: bytes) -> None:
            self._native = _zstandard.ZstdCompressionDict(content)

    def compress(data, level=3, zstd_dict=None):
        native = zstd_dict._native if zstd_dict is not None else None
        return _zstandard.ZstdCompressor(level=level, dict_data=native).compress(data)

    def decompress(data, zstd_dict=None):
        native = zstd_dict._native if zstd_dict is not None else None
        return _zstandard.ZstdDecompressor(dict_data=native).decompress(data)

    zstd = types.SimpleNamespace(
        ZstdDict=ZstdDict,
        compress=compress,
        decompress=decompress,
    )
import copy as _copy
import functools
import hashlib
import logging
import os
import tempfile
import time
from collections import OrderedDict
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import diskcache

from crawl import appconfig
from crawl.ports import CachePort, FetchRecord, PortError

CACHE_SCHEMA_VERSION = 1
DICT_FILENAME = "zstd.dict"
_ZSTD_LEVEL = 3
# Prefixes compressed bodies so get can tell them from raw bytes. The hash
# check runs first, so a raw body that happens to start with this never gets
# decompressed: its hash already matches content_hash.
_ZSTD_MAGIC = b"\x00crawl-zstd\x00"
logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class CacheRecord:
    schema_version: int
    fetch: FetchRecord
    content_hash: str
    validators: dict[str, str] = field(default_factory=dict)
    provenance: dict[str, Any] = field(default_factory=dict)
    expires_at: float | None = None


@dataclass(frozen=True, slots=True)
class ResultRecord:
    schema_version: int
    status: str
    fields: dict[str, Any]
    errors: list[str]
    key_hash: str


RESULT_SCHEMA_VERSION = 2
INDEX_PREFIX = "index:"


class DiskCachePort(CachePort):
    """CachePort over diskcache; one row per key, caller-driven freshness.

    F.3 hot tier: verified, decompressed records ride a small in-process LRU
    in front of the disk rows, so a repeat read skips the SQLite read, the
    zstd decompress and the hash re-verification. CRAWL_CACHE_MEM=0 disables
    it (default on). Bounds: 64 entries, 512 KB body cap (32 MB worst case);
    the caps are memory knobs, not behavior - hits return the same verified
    content either way (a deep copy, so callers can never alias the tier).
    """

    _HOT_MAX_ENTRIES = 64
    _HOT_MAX_BODY = 512 * 1024

    def __init__(self, directory: str | Path) -> None:
        self._cache = diskcache.Cache(str(directory))
        self._dict_path = Path(directory) / DICT_FILENAME
        self._dict: zstd.ZstdDict | None = None
        self._dict_checked = False
        self._hot: OrderedDict[str, CacheRecord] = OrderedDict()
        self._closed = False

    def _hot_enabled(self) -> bool:
        return appconfig.env_flag("CRAWL_CACHE_MEM", True)

    def get(self, key: str) -> FetchRecord | None:
        record = self.get_record(key)
        return record.fetch if record is not None else None

    def get_provenance(self, key: str) -> dict[str, Any]:
        record = self.get_record(key)
        return dict(record.provenance) if record is not None else {}

    def get_record(self, key: str) -> CacheRecord | None:
        if self._hot_enabled() and self._hot:
            hot = self._hot.get(key)
            if hot is not None:
                if hot.expires_at is not None and time.time() > hot.expires_at:
                    self._hot.pop(key, None)
                    return None
                # Verified at put/read time; a deep copy keeps the tier
                # immune to caller mutation (bytes are shared, dicts copy).
                self._hot.move_to_end(key)
                return _copy.deepcopy(hot)
        try:
            entry = self._cache.get(key)
        except Exception:  # noqa: BLE001 - disk rows are untrusted bytes
            entry = None
        if not isinstance(entry, CacheRecord):
            if entry is not None:
                self._drop(key, f"row is {type(entry).__name__}, not CacheRecord")
            return None
        if entry.schema_version != CACHE_SCHEMA_VERSION:
            self._drop(
                key, f"schema {entry.schema_version} != {CACHE_SCHEMA_VERSION}"
            )
            return None
        # A row pickled before the validators slot passes every check above
        # but crashes the pipeline on read; the current shape is verified
        # here so an unreadable row is a miss, never a bad replay.
        fetch = entry.fetch
        if not isinstance(fetch, FetchRecord) or not hasattr(fetch, "validators"):
            self._drop(key, "fetch shape is stale or foreign")
            return None
        if entry.expires_at is not None and time.time() > entry.expires_at:
            self._drop(key, "expired")
            return None
        stored = fetch.body
        try:
            if _hash(stored) == entry.content_hash:
                return entry
        except TypeError:
            self._drop(key, "body is not bytes")
            return None
        body = _decompress_body(stored, self._zstd_dict())
        if body is None or _hash(body) != entry.content_hash:
            self._drop(key, "content hash mismatch")
            return None
        verified = replace(entry, fetch=replace(fetch, body=body))
        if self._hot_enabled() and len(body) <= self._HOT_MAX_BODY:
            self._hot[key] = verified
            self._hot.move_to_end(key)
            while len(self._hot) > self._HOT_MAX_ENTRIES:
                self._hot.popitem(last=False)
        return verified

    def put(
        self,
        key: str,
        record: FetchRecord,
        *,
        validators: dict[str, str] | None = None,
        provenance: dict[str, Any] | None = None,
        expires_at: float | None = None,
    ) -> None:
        """Stores a row; a write failure is a later miss, not a failed crawl."""
        content_hash = _hash(record.body)  # raw bytes; replay keys hash the same body
        stored = record
        if record.body and _zstd_enabled():
            packed = _compress_body(record.body, self._zstd_dict())
            if packed is not None:
                stored = replace(record, body=packed)
        entry = CacheRecord(
            schema_version=CACHE_SCHEMA_VERSION,
            fetch=stored,
            content_hash=content_hash,
            validators=dict(validators or {}),
            provenance=dict(provenance or {}),
            expires_at=expires_at,
        )
        try:
            self._cache.set(key, entry)
        except Exception as exc:  # noqa: BLE001 - fail open, a later get misses
            logger.warning("cache put failed for %s: %s", key, exc)

    def get_result(self, key: str) -> dict[str, Any] | None:
        """Replay an extraction row; corrupt, foreign or stale rows miss."""
        try:
            entry = self._cache.get(key)
        except Exception:  # noqa: BLE001 - disk rows are untrusted bytes
            entry = None
        if not isinstance(entry, ResultRecord):
            if entry is not None:
                self._drop(key, f"result row is {type(entry).__name__}")
            return None
        if entry.schema_version != RESULT_SCHEMA_VERSION:
            self._drop(
                key, f"result schema {entry.schema_version} != {RESULT_SCHEMA_VERSION}"
            )
            return None
        if entry.key_hash != _hash(key.encode("utf-8")):
            self._drop(key, "result key hash mismatch")
            return None
        return {
            "status": entry.status,
            "fields": dict(entry.fields),
            "errors": list(entry.errors),
        }

    def put_result(
        self,
        key: str,
        *,
        status: str,
        fields: dict[str, Any],
        errors: list[str],
    ) -> None:
        """Stores an extraction row; a write failure is a later miss."""
        entry = ResultRecord(
            schema_version=RESULT_SCHEMA_VERSION,
            status=status,
            fields=dict(fields),
            errors=list(errors),
            key_hash=_hash(key.encode("utf-8")),
        )
        try:
            self._cache.set(key, entry)
        except Exception as exc:  # noqa: BLE001 - fail open, a later get misses
            logger.warning("result cache put failed for %s: %s", key, exc)

    def index_get(self, url: str) -> dict[str, Any] | None:
        """Last stored body hash, store time and origin validators; corrupt misses."""
        row = self.get_result(f"{INDEX_PREFIX}{url}")
        if row is None:
            return None
        fields = row["fields"]
        body_hash, ts = fields.get("body_hash"), fields.get("ts")
        if not isinstance(body_hash, str) or len(body_hash) != 64:
            return None
        if any(char not in "0123456789abcdef" for char in body_hash):
            return None
        if isinstance(ts, bool) or not isinstance(ts, (int, float)):
            return None
        validators = fields.get("validators", {})
        if not isinstance(validators, dict) or any(
            not isinstance(key, str) or not isinstance(value, str)
            for key, value in validators.items()
        ):
            return None
        return {"body_hash": body_hash, "ts": ts, "validators": dict(validators)}

    def index_put(
        self,
        url: str,
        body_hash: str,
        validators: dict[str, str] | None = None,
    ) -> None:
        self.put_result(
            f"{INDEX_PREFIX}{url}",
            status="ok",
            fields={
                "body_hash": body_hash,
                "ts": time.time(),
                "validators": dict(validators or {}),
            },
            errors=[],
        )

    def _zstd_dict(self) -> zstd.ZstdDict | None:
        if not self._dict_checked:
            self._dict_checked = True
            try:
                if self._dict_path.is_file():
                    self._dict = zstd.ZstdDict(self._dict_path.read_bytes())
            except Exception as exc:  # noqa: BLE001 - an unusable dict means no dict
                logger.warning("cache zstd dictionary is unusable: %s", exc)
        return self._dict

    def close(self) -> None:
        self._closed = True
        self._hot.clear()
        self._cache.close()

    def _drop(self, key: str, reason: str) -> None:
        self._hot.pop(key, None)
        try:
            self._cache.delete(key)
        except Exception:  # noqa: BLE001 - the row is already untrustworthy
            pass
        logger.warning("cache row dropped for %s: %s", key, reason)


def _zstd_enabled() -> bool:
    return appconfig.env_flag("CRAWL_CACHE_ZSTD", True)


def _compress_body(body: bytes, zdict: zstd.ZstdDict | None) -> bytes | None:
    """Compressed bytes with the magic prefix, or None when raw is smaller."""
    try:
        packed = zstd.compress(body, _ZSTD_LEVEL, zstd_dict=zdict)
    except Exception:  # noqa: BLE001 - an uncompressed row is always correct
        return None
    if len(packed) >= len(body):
        return None
    return _ZSTD_MAGIC + packed


def _decompress_body(stored: bytes, zdict: zstd.ZstdDict | None) -> bytes | None:
    if not isinstance(stored, bytes) or not stored.startswith(_ZSTD_MAGIC):
        return None
    try:
        return zstd.decompress(stored[len(_ZSTD_MAGIC) :], zstd_dict=zdict)
    except Exception:  # noqa: BLE001 - a row that will not decompress is a miss
        return None


def _hash(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def default_cache_port() -> DiskCachePort:
    directory = str(appconfig.value("CRAWL_CACHE_DIR") or "") or str(
        Path(tempfile.gettempdir()) / "crawl-cache"
    )
    # diskcache unpickles rows. A planted row is code execution, so the
    # cache directory must be ours alone: refuse a symlink, refuse any
    # directory owned by another user (private or not), and tighten loose
    # permissions on one we own.
    path = Path(directory)
    if path.is_symlink():
        raise PortError(f"cache dir is a symlink: {directory}")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.stat().st_uid != os.getuid():
        raise PortError(f"cache dir owned by another user: {directory}")
    if path.stat().st_mode & 0o077:
        path.chmod(0o700)
    # F.3: one instance per directory per process, so the hot tier and the
    # SQLite connection survive across crawls (the daemon path constructs
    # this per request). A closed memo is invalidated, never handed out.
    port = _memoized_port(directory, _zstd_enabled())
    if port._closed:
        _memoized_port.cache_clear()
        port = _memoized_port(directory, _zstd_enabled())
    return port


@functools.lru_cache(maxsize=4)
def _memoized_port(directory: str, zstd: bool) -> DiskCachePort:
    return DiskCachePort(directory)

