"""Unapplied candidate: recover blocked justice.gov press releases via the
anonymous DOJ News API.

Route (researched, 3/21 URLs live-proven):
    slug -> title phrase -> GET /api/v1/press_releases.json?parameters[title]=...
    exact-match the requested URL -> uuid
    GET /api/v1/press_releases/{uuid}.json -> results[0].body

No key, no cookie, no browser, stdlib only. Network lives behind _get so the
whole decision path is testable offline.

Contract: fetch_text(url) returns the press release body HTML, or None. It
never raises for bad input, bad payloads or network failures.
"""
from __future__ import annotations

import json
import re
import urllib.parse

from crawl._internal import plain_http

_HOST = "www.justice.gov"
_LIST_API = f"https://{_HOST}/api/v1/press_releases.json"
_RECORD_API = f"https://{_HOST}/api/v1/press_releases/{{uuid}}.json"
# One record is a few KB; 512 KB matches the crawl's other owned-HTTP lanes.
_MAX_BODY = 512_000
# Each phrase is one list request. Six covers the researched retry worst case.
_MAX_TITLE_QUERIES = 6
_URL_RE = re.compile(r"^/([^/]+)/pr/([\w-]+)/?$")


def _slug_to_phrases(slug: str) -> list[str]:
    """Slug words as successively shorter title queries, longest first.

    A trailing bare number is a listing uniqueness suffix, not part of the
    title (e.g. ``bank-robbery-0``), so it is dropped before querying.
    """
    words = urllib.parse.unquote(slug).replace("-", " ").split()
    if len(words) > 1 and words[-1].isdigit():
        words = words[:-1]
    phrases = [" ".join(words[:n]) for n in range(len(words), 3, -1)]
    return phrases or ([" ".join(words)] if words else [])


def _normalize(url: str) -> str:
    """host + path, with scheme, query, fragment, trailing slash removed."""
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    return host + urllib.parse.unquote(parts.path).rstrip("/")


def pick_uuid(payload: dict, target_url: str) -> str | None:
    """The uuid whose url is the requested URL, exactly. Never candidate 0."""
    results = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(results, list):
        return None
    target = _normalize(target_url)
    for item in results:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "")
        uuid = str(item.get("uuid") or "")
        if url and uuid and _normalize(url) == target:
            return uuid
    return None


def _decode(raw: bytes) -> dict | None:
    if len(raw) > _MAX_BODY:
        return None
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


_get = plain_http.getter("application/json", "crawl/0.1", _MAX_BODY)


def fetch_text(url: str, *, timeout: float = 10.0) -> str | None:
    """Press release body HTML for ``url``, or None. See module docstring.

    ``timeout`` applies to each request, so a retry costs two timeouts in the
    worst case. Callers holding a deadline should pass min(remaining(), ...).
    """
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    match = _URL_RE.match(urllib.parse.unquote(parts.path))
    if host != _HOST or match is None:
        return None

    for phrase in _slug_to_phrases(match.group(2))[:_MAX_TITLE_QUERIES]:
        query = urllib.parse.urlencode(
            {"parameters[title]": phrase, "pagesize": 50, "fields": "title,url,uuid"}
        )
        try:
            raw, status = _get(f"{_LIST_API}?{query}", timeout)
        except OSError:
            return None
        if status != 200:
            return None
        payload = _decode(raw)
        if payload is None:
            # A malformed or oversized response is a broken endpoint, not a
            # missing title match. Retrying shorter phrases cannot heal it.
            return None
        uuid = pick_uuid(payload, url)
        if uuid is None:
            continue
        query = urllib.parse.urlencode(
            {"fields": "title,url,uuid,body"}
        )
        try:
            raw, status = _get(f"{_RECORD_API.format(uuid=uuid)}?{query}", timeout)
        except OSError:
            return None
        if status != 200:
            return None
        payload = _decode(raw)
        if payload is None:
            return None
        results = payload.get("results")
        if not isinstance(results, list) or not results:
            return None
        body = results[0].get("body") if isinstance(results[0], dict) else None
        if not isinstance(body, str) or not body.strip():
            return None
        return body
    return None
