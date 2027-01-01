"""Stack Overflow question text via the Stack Exchange API.

Route (live-proven 2026-11-23, this egress):
    /questions/{id} -> GET https://api.stackexchange.com/2.3/questions/{id}
                       ?site=stackoverflow&filter=withbody
    exact-match question_id + link, then return item.body wrapped with title.

No key, no cookie, stdlib only. _get is the network seam so the whole
decision path runs offline.

Contract: fetch_text(url) returns an HTML document for that exact question,
or None. Never raises for bad input, bad payloads or network failures.

Shortcut limits:
- Exact identity is the numeric question_id and the numeric id in the API
  link. Slugs are mutable and are ignored.
- 512 KB cap; a question page larger than that returns None.
- Only stackoverflow.com /questions/{id} paths are accepted; /unanswered,
  tag pages and the homepage are left to the live lane.
"""
from __future__ import annotations

import html
import json
import re
import urllib.error
import urllib.parse

from crawl._internal import plain_http

_HOSTS = frozenset({"stackoverflow.com", "www.stackoverflow.com"})
_API = "https://api.stackexchange.com/2.3/questions/{qid}"
_ANSWERS_API = "https://api.stackexchange.com/2.3/questions/{qid}/answers"
_MAX_ANSWERS = 100
_MAX_ANSWER_CHARS = 300_000
_QPATH = re.compile(r"^/questions/(\d+)(?:/([^/?#]*))?/?$")
_MAX_BODY = 512_000


def parse_question(url: str) -> tuple[str, str] | None:
    """``(question_id, slug)`` from a stackoverflow.com question path."""
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if (parts.hostname or "").lower() not in _HOSTS:
        return None
    match = _QPATH.match(urllib.parse.unquote(parts.path))
    if match is None:
        return None
    return match.group(1), urllib.parse.unquote(match.group(2) or "")


def _normalize(url: str) -> str:
    """host (www. stripped) + path, scheme/query/fragment/trailing slash removed."""
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    return host.removeprefix("www.") + urllib.parse.unquote(parts.path).rstrip("/")


def _matches(item: dict, qid: str, slug: str, target_url: str) -> bool:
    if str(item.get("question_id") or "") != qid:
        return False
    link = str(item.get("link") or "")
    parsed = parse_question(link)
    if parsed is None or parsed[0] != qid:
        return False
    if _normalize(link).split("/questions/" + qid)[0] != _normalize(target_url).split("/questions/" + qid)[0]:
        return False
    return True


def _decode(raw: bytes) -> dict | None:
    if len(raw) > _MAX_BODY:
        return None
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


_get = plain_http.getter("application/json", "crawl/0.1", _MAX_BODY)


def _answers_html(qid: str, timeout: float) -> str:
    """Exact question's answers as HTML. Failure returns an empty string."""
    query = urllib.parse.urlencode({
        "site": "stackoverflow", "filter": "withbody",
        "pagesize": _MAX_ANSWERS, "sort": "votes",
    })
    try:
        raw, status = _get(_ANSWERS_API.format(qid=qid) + "?" + query, timeout)
    except (OSError, ValueError, urllib.error.URLError):
        return ""
    payload = _decode(raw) if status == 200 else None
    items = (payload or {}).get("items")
    if not isinstance(items, list):
        return ""
    parts: list[str] = []
    total = 0
    for item in items:
        body = item.get("body") if isinstance(item, dict) else None
        if not isinstance(body, str) or not body.strip():
            continue
        if total + len(body) > _MAX_ANSWER_CHARS:
            break
        parts.append(body)
        total += len(body)
    return '<section id="answers">' + "".join(parts) + "</section>" if parts else ""


def fetch_text(url: str, *, timeout: float = 10.0) -> str | None:
    """HTML for the exact question and its answers, or None. Never raises."""
    parsed = parse_question(url)
    if parsed is None:
        return None
    qid, slug = parsed
    query = urllib.parse.urlencode({"site": "stackoverflow", "filter": "withbody"})
    try:
        raw, status = _get(f"{_API.format(qid=qid)}?{query}", timeout)
    except (OSError, ValueError, urllib.error.URLError):
        return None
    if status != 200:
        return None
    payload = _decode(raw)
    if payload is None or payload.get("error_id"):
        return None
    items = payload.get("items")
    if not isinstance(items, list) or len(items) != 1:
        return None
    item = items[0]
    if not isinstance(item, dict) or not _matches(item, qid, slug, url):
        return None
    body = item.get("body")
    title = item.get("title")
    if not isinstance(body, str) or not body.strip() or not isinstance(title, str):
        return None
    return (
        "<!DOCTYPE html><html><head><meta charset=\"utf-8\"><title>"
        + html.escape(title)
        + "</title></head><body><h1>"
        + html.escape(title)
        + "</h1>"
        + body
        + _answers_html(qid, timeout)
        + "</body></html>"
    )
