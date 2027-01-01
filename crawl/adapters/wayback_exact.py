"""Exact Wayback capture recovery for archived TRACE pages.

The ladder asks ``archive.org/wayback/available`` for the closest capture,
then replays it. That endpoint does not report the capture's
HTTP status. When the closest capture is a 202 or 3xx (common for
async publisher endpoints), replay returns the Wayback calendar page:
a 200 response titled "Wayback Machine" with 212-280 chars of
"About this capture / TIMESTAMPS / success / fail" chrome. The
pipeline ships it as ``status=ok, level=complete`` and the TRACE judge
calls it not_accessed. 12 of 334 losses in trace-v6-final3 have that
body, across sec.gov, census, ballotpedia, cancer.jmir, adb,
copernicus, tamu, and others.

Route (live-proven 2026-11-23, this egress):
    CDX API, exact original URL, ``filter=statuscode:200``
    -> newest surviving capture
    -> GET /web/{ts}/{url} with the ladder's own User-Agent
    -> reject calendar and bot-block bodies, try older captures

Free public archive, no key. The module only ever connects to
``web.archive.org``; the target URL travels inside the path as data.
``_get`` is the network seam, so the decision path runs offline.

Contract: ``fetch_capture(url, timeout)`` returns ``(body, timestamp)``
or None. It never raises for bad input, bad payloads or network
failures.

Shortcut limits (upgrade when one bites):
- Status 200 only. A 202 capture that later turns into a page is
  ignored, which is the point.
- Plain replay, not ``id_``: the raw modifier got a 429 from this
  egress while the plain form returned 431 KB of article HTML.
- Exact original URL only, no host wildcard and no prefix match. A
  capture whose original differs by scheme, slash or query is not a
  match for the requested page.
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

_WEB = "https://web.archive.org"
_CDX = f"{_WEB}/cdx/search/cdx"
_REPLAY = f"{_WEB}/web/{{ts}}/{{url}}"
_CDX_FIELDS = ("timestamp", "original", "statuscode", "mimetype")
_MAX_BODY = 25_000_000
_MAX_CAPTURES = 50
_MAX_REPLAYS = 5
_TS_RE = re.compile(r"\d{14}")
_UA = "crawl/0.1"
# The calendar page carries both strings in its first screenful; a real
# article never does.
_SHELL_MARKERS = (b"about this capture", b"timestamps")
_BOT_MARKER = b"suspected abusive bot"
_ANUBIS_MARKER = b"this site uses anubis"
_ARCHIVE_HOSTS = (
    "archive.org",
    "archive.ph",
    "archive.md",
    "archive.li",
    "archive.is",
    "archive.today",
    "commoncrawl.org",
    "arquivo.pt",
)


def _get(url: str, timeout: float) -> tuple[bytes, int, str]:
    req = urllib.request.Request(
        url, headers={"User-Agent": _UA, "Accept": "*/*"}
    )
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return response.read(_MAX_BODY + 1), int(response.status), str(response.url)


def _accepted_target(url: str) -> str | None:
    """Host of ``url`` when the target is a fetchable public document."""
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("http", "https") or not host:
        return None
    if host.endswith(_ARCHIVE_HOSTS):
        return None
    return host


def _cdx_url(url: str) -> str:
    query = urllib.parse.urlencode(
        {
            "url": url,
            "output": "json",
            "fl": ",".join(_CDX_FIELDS),
            "filter": "statuscode:200",
            "limit": str(_MAX_CAPTURES),
        }
    )
    return f"{_CDX}?{query}"


def _parse_captures(raw: bytes, url: str) -> list[str]:
    """Timestamps whose original is ``url`` exactly and status is 200."""
    try:
        rows = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return []
    if not isinstance(rows, list) or len(rows) < 2:
        return []
    header = rows[0]
    if not isinstance(header, list):
        return []
    try:
        index = {name: header.index(name) for name in _CDX_FIELDS[:3]}
    except ValueError:
        return []
    out = []
    for row in rows[1:]:
        if not isinstance(row, list):
            continue
        width = max(index.values()) + 1
        if len(row) < width:
            continue
        timestamp = str(row[index["timestamp"]])
        original = str(row[index["original"]])
        status = str(row[index["statuscode"]])
        if status != "200" or original != url:
            continue
        if _TS_RE.fullmatch(timestamp) is None:
            continue
        out.append(timestamp)
    return out


def _junk(body: bytes) -> bool:
    head = body[:12_000].lower()
    if _BOT_MARKER in head or _ANUBIS_MARKER in head:
        return True
    return all(marker in head for marker in _SHELL_MARKERS)


def _web_archive(url: str) -> bool:
    try:
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
    except ValueError:
        return False
    return host in ("web.archive.org", "www.web.archive.org")


def fetch_capture(url: str, *, timeout: float = 20.0) -> tuple[bytes, str] | None:
    """Newest usable status-200 capture of ``url``, else None.

    ``timeout`` is one budget for the CDX lookup and every replay, not
    a fresh copy per request. Callers holding a deadline should pass
    ``min(remaining(), ...)``.
    """
    if _accepted_target(url) is None:
        return None
    deadline = time.monotonic() + timeout

    def left() -> float:
        return max(0.1, deadline - time.monotonic())

    try:
        raw, status, _ = _get(_cdx_url(url), left())
    except (OSError, urllib.error.URLError, ValueError):
        return None
    if status >= 400 or not raw or len(raw) > _MAX_BODY:
        return None
    timestamps = _parse_captures(raw, url)
    if not timestamps:
        return None

    # CDX lists oldest first; the newest capture is the live page shape.
    for timestamp in list(reversed(timestamps))[:_MAX_REPLAYS]:
        if time.monotonic() >= deadline:
            break
        replay = _REPLAY.format(ts=timestamp, url=url)
        try:
            body, status, final = _get(replay, left())
        except (OSError, urllib.error.URLError, ValueError):
            continue
        if status >= 400 or not body or len(body) > _MAX_BODY:
            continue
        if not _web_archive(final):
            continue
        if _junk(body):
            continue
        return body, timestamp
    return None
