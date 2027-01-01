"""Public-archive reach recovery (Wayback Machine), the polite path.

When a live fetch fails or stays blocked, the closest public Wayback snapshot
often still holds pages that refuse every live backend. The origin never sees these requests. The result is honestly
labeled archival, not live. Plain replay only: the ``2id_`` wildcard variant is
429'd by archive.org's bot filter from this egress, so it is not used.
"""

from __future__ import annotations

import asyncio
import json
import re
import urllib.parse
import urllib.request

from crawl._internal import plain_http
from crawl.net import is_public_host
from crawl.ports import FetchRecord, PortError

_AVAILABILITY = "https://archive.org/wayback/available?url="
_TS_RE = re.compile(r"\d{14}")


def _is_local(host: str) -> bool:
    # Archive targets are fetched live, so resolve DNS like the HTTP lane.
    return not is_public_host(host, resolve=True)


def _get(url: str, timeout: float) -> tuple[bytes, int, str]:
    plain_http.check_url(url)
    req = urllib.request.Request(url, headers={"User-Agent": "crawl/0.1"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read(), resp.status, str(resp.url)


def _closest_ts(url: str, timeout: float) -> str:
    api = _AVAILABILITY + urllib.parse.quote(url, safe="")
    try:
        raw, status, _ = _get(api, timeout)
    except OSError:
        return ""
    if status >= 400:
        return ""
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return ""
    snapshots = data.get("archived_snapshots") if isinstance(data, dict) else None
    closest = snapshots.get("closest") if isinstance(snapshots, dict) else None
    if not isinstance(closest, dict) or not closest.get("available"):
        return ""
    ts = str(closest.get("timestamp") or "")
    if _TS_RE.fullmatch(ts):
        return ts
    m = re.search(r"/web/(\d{14})", str(closest.get("url") or ""))
    return m.group(1) if m else ""


async def wayback_fetch(url: str, *, timeout: float = 20.0) -> tuple[FetchRecord, str]:
    """Closest Wayback snapshot as ``(record, timestamp)``; PortError if none."""
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    if not host or host.endswith("archive.org") or _is_local(host):
        raise PortError("wayback: local/archive target not recoverable")
    ts = await asyncio.to_thread(_closest_ts, url, timeout)
    if not ts:
        raise PortError("wayback: no snapshot")
    snapshot = f"https://web.archive.org/web/{ts}/{url}"
    try:
        raw, status, final = await asyncio.to_thread(_get, snapshot, timeout)
    except OSError as exc:
        raise PortError(f"wayback: {exc}") from exc
    if status >= 400 or not raw:
        raise PortError(f"wayback: snapshot HTTP {status}")
    return FetchRecord(url=url, status=200, body=raw, final_url=final or snapshot), ts


_ARCHIVE_TODAY_HOSTS = ("archive.ph", "archive.md", "archive.li", "archive.is")
_MEMGATOR = "https://memgator.cs.odu.edu/timemap/json/"
_MEMGATOR_MAX = 3
_CC_DATA = "https://data.commoncrawl.org"
_CC_INDEX_BASE = _CC_DATA + "/cc-index/collections"
_CC_COLINFO = "https://index.commoncrawl.org/collinfo.json"
_CC_CRAWL_CAP = 4
_CC_BLOCKS = 3


def _get_range(url: str, range_header: str, timeout: float):
    plain_http.check_url(url)
    req = urllib.request.Request(
        url, headers={"User-Agent": "crawl/0.1", "Range": range_header}
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        headers = {k.lower(): v for k, v in resp.headers.items()}
        return resp.read(), resp.status, headers


async def memgator_fetch(url: str, *, timeout: float = 20.0) -> tuple[FetchRecord, str]:
    """Aggregated Memento snapshot. Free, no key, no browser install."""
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    if not host or _is_local(host):
        raise PortError("memgator: local target not recoverable")
    api = _MEMGATOR + urllib.parse.quote(url, safe="")
    try:
        raw, status, _ = await asyncio.to_thread(_get, api, timeout)
    except OSError as exc:
        raise PortError(f"memgator: {exc}") from exc
    if status >= 400:
        raise PortError(f"memgator: timemap HTTP {status}")
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
        mementos = data["mementos"]["list"]
    except (ValueError, KeyError, TypeError):
        raise PortError("memgator: malformed timemap")
    for item in mementos[:_MEMGATOR_MAX]:
        target = str(item.get("uri") or "")
        if not urllib.parse.urlsplit(target).hostname:
            continue
        try:
            body, status, final = await asyncio.to_thread(_get, target, timeout)
        except OSError:
            continue
        if status < 400 and body:
            return (
                FetchRecord(url=url, status=200, body=body, final_url=final or target),
                str(item.get("datetime") or ""),
            )
    raise PortError("memgator: no usable memento")


async def archive_today_fetch(url: str, *, timeout: float = 15.0) -> tuple[FetchRecord, str]:
    """archive.today /newest/ replay across 4 hosts; PortError if none.

    The timestamp is "" (unknown, not fabricated): /newest/ does not expose
    one reliably. Honest labeling is done by the caller.
    """
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    if not host or host.endswith(_ARCHIVE_TODAY_HOSTS) or host.endswith("archive.org") or _is_local(host):
        raise PortError("archive.today: local/archive target not recoverable")
    for ah in _ARCHIVE_TODAY_HOSTS:
        snapshot = f"https://{ah}/newest/{url}"
        try:
            raw, status, _ = await asyncio.to_thread(_get, snapshot, timeout)
        except OSError:
            continue
        if status >= 400 or not raw:
            continue
        return FetchRecord(url=url, status=200, body=raw, final_url=snapshot), ""
    raise PortError("archive.today: no snapshot")


def _cc_crawls() -> list[str]:
    try:
        raw, status, _ = _get(_CC_COLINFO, 15.0)
    except OSError:
        return []
    if status >= 400:
        return []
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return []
    return [str(c["id"]) for c in data if isinstance(c, dict) and c.get("id")][:_CC_CRAWL_CAP]


def _cc_urlkey(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    return ",".join(reversed(host.split("."))) + ")" + parts.path.lower().rstrip("/")


def _cc_url_parts(url: str) -> tuple[str, str, str]:
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    query = "&".join(sorted(parts.query.split("&"))) if parts.query else ""
    return host, parts.path.lower().rstrip("/"), query


def _cc_url_match(target: str, candidate: str, exact: bool = False) -> bool:
    th, tp, tq = _cc_url_parts(target)
    ch, cp, cq = _cc_url_parts(candidate)
    if th != ch:
        return False
    if tp == cp:
        return (not tq) or tq == cq
    if exact:
        return False
    return (not tq) and cp.startswith(tp + "/")


def _cc_scan_block(raw: bytes, url: str) -> dict | None:
    best = None
    for line in raw.split(b"\n"):
        if not line:
            continue
        try:
            key, _, rest = line.partition(b" ")
            ts, _, payload = rest.partition(b" ")
            obj = json.loads(payload)
            if str(obj.get("status")) != "200":
                continue
            if "html" not in str(obj.get("mime") or "").lower():
                continue
            cap = {
                "url": str(obj.get("url") or ""), "timestamp": ts.decode("ascii", "replace"),
                "filename": str(obj.get("filename") or ""),
                "offset": int(obj.get("offset") or 0), "length": int(obj.get("length") or 0),
                "key": key.decode("utf-8", "replace"),
            }
        except (ValueError, TypeError):
            continue
        if not cap["filename"] or not cap["offset"] or not cap["length"]:
            continue
        if not _cc_url_match(url, cap["url"]):
            continue
        if _cc_url_match(url, cap["url"], exact=True):
            return cap
        if best is None:
            best = cap
    return best


def _cc_find_capture(crawl: str, url: str, timeout: float) -> dict | None:
    import gzip

    hint = _cc_urlkey(url).encode("utf-8")
    cluster = f"{_CC_INDEX_BASE}/{crawl}/indexes/cluster.idx"
    try:
        _, status, headers = _get_range(cluster, "bytes=0-0", timeout)
        if status != 206:
            return None
        total = int(headers["content-range"].rsplit("/", 1)[1])
    except (OSError, KeyError, ValueError):
        return None
    if total <= 0:
        return None
    lo, hi = 0, total
    for _ in range(32):
        if hi - lo <= 1:
            break
        mid = (lo + hi) // 2
        try:
            body, status, _ = _get_range(cluster, f"bytes={mid}-{min(mid + 4095, total - 1)}", timeout)
        except OSError:
            return None
        if status != 206:
            return None
        newline = body.find(b"\n")
        if newline < 0:
            hi = mid
            continue
        line = body[newline + 1:].split(b"\n", 1)[0]
        if not line:
            hi = mid
            continue
        if line.split(b" ", 1)[0] <= hint:
            lo = mid + newline + 1
        else:
            hi = mid
    try:
        body, status, _ = _get_range(cluster, f"bytes={lo}-{min(lo + 8191, total - 1)}", timeout)
    except OSError:
        return None
    if status != 206:
        return None
    entries = [line.split() for line in body.split(b"\n") if line.split() and len(line.split()) >= 6]
    index = -1
    for n, parts in enumerate(entries):
        if parts[0] <= hint:
            index = n
        else:
            break
    if index < 0:
        return None
    for parts in entries[index:index + _CC_BLOCKS]:
        try:
            cdx = f"{_CC_INDEX_BASE}/{crawl}/indexes/{parts[2].decode()}"
            raw, status, _ = _get_range(cdx, f"bytes={int(parts[3])}-{int(parts[3]) + int(parts[4]) - 1}", 30)
            if status != 206:
                continue
            capture = _cc_scan_block(gzip.decompress(raw), url)
        except (OSError, ValueError, IndexError, UnicodeDecodeError):
            continue
        if capture:
            return capture
    return None


def _split_header_block(buf: bytes):
    index = buf.find(b"\r\n\r\n")
    if index >= 0:
        return buf[:index], buf[index + 4:]
    index = buf.find(b"\n\n")
    if index >= 0:
        return buf[:index], buf[index + 2:]
    return None


def _cc_warc_response(filename: str, offset: int, length: int, timeout: float):
    import gzip
    import zlib

    try:
        raw, status, _ = _get_range(f"{_CC_DATA}/{filename}", f"bytes={offset}-{offset + length - 1}", timeout)
        if status != 206:
            return None
        member = _split_header_block(gzip.decompress(raw))
        if member is None:
            return None
        http = member[1]
        head, body = _split_header_block(http)
        if head is None or body is None:
            return None
        lines = head.splitlines()
        code = int(lines[0].split()[1])
    except (OSError, ValueError, IndexError, TypeError):
        return None
    ctype, encoding = "", ""
    for line in lines[1:]:
        low = line.lower()
        if low.startswith(b"content-type:"):
            ctype = line.split(b":", 1)[1].decode("latin-1").strip()
        elif low.startswith(b"content-encoding:"):
            encoding = line.split(b":", 1)[1].decode("latin-1").strip().lower()
    try:
        if encoding in ("gzip", "x-gzip"):
            body = gzip.decompress(body)
        elif encoding == "deflate":
            body = zlib.decompress(body)
        elif encoding and encoding != "identity":
            return None
    except (OSError, ValueError):
        return None
    return code, ctype, body


async def commoncrawl_fetch(url: str, *, timeout: float = 20.0) -> tuple[FetchRecord, str]:
    """Common Crawl WARC replay (raw index path); PortError if no capture."""
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    if not host or host.endswith(("commoncrawl.org", "archive.org")) or _is_local(host):
        raise PortError("commoncrawl: local/archive target not recoverable")
    crawls = await asyncio.to_thread(_cc_crawls)
    if not crawls:
        raise PortError("commoncrawl: crawl list unavailable")
    for crawl in crawls:
        capture = await asyncio.to_thread(_cc_find_capture, crawl, url, timeout)
        if not capture:
            continue
        parsed = await asyncio.to_thread(
            _cc_warc_response, capture["filename"], capture["offset"], capture["length"], timeout
        )
        if not parsed:
            continue
        code, _ctype, body = parsed
        if code >= 400 or not body:
            continue
        return (
            FetchRecord(url=url, status=code, body=body, final_url=capture.get("url") or url),
            capture["timestamp"],
        )
    raise PortError("commoncrawl: no capture")
