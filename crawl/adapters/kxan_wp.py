"""KXAN exact article recovery through its public WordPress REST API."""
from __future__ import annotations

import html
import json
import re
import urllib.error
import urllib.parse

from crawl._internal import plain_http

_HOST = "www.kxan.com"
_SEARCH = "https://www.kxan.com/wp-json/wp/v2/search?search={query}&per_page=5"
_POST = "https://www.kxan.com/wp-json/wp/v2/posts/{post_id}"
_EXACT = "https://www.kxan.com/wp-json/wp/v2/posts?slug={slug}"
_STOP = frozenset({"with", "from", "the", "and", "for", "into", "about", "after"})
_MAX_BODY = 2_000_000


def parse_article(url: str) -> str | None:
    try:
        p = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if (p.hostname or "").lower() != _HOST:
        return None
    match = re.search(r"/([^/?#]+)/?$", p.path)
    if match is None:
        return None
    slug = urllib.parse.unquote(match.group(1))
    return slug if re.fullmatch(r"[a-z0-9-]{4,120}", slug) else None


_get = plain_http.getter("application/json", "crawl/0.1 (exact KXAN route)", _MAX_BODY)


def _tokens(value: str) -> frozenset[str]:
    words = re.split(r"[^a-z0-9]+", value.lower())
    return frozenset(word for word in words if len(word) >= 4 and word not in _STOP)


def render(item: dict, url: str) -> str | None:
    link = str(item.get("link") or "").rstrip("/")
    exact = link == url.rstrip("/")
    wanted = _tokens(urllib.parse.urlsplit(url).path)
    found = _tokens(urllib.parse.urlsplit(link).path)
    overlap = len(wanted & found) / max(1, len(wanted))
    if not exact and not (
        urllib.parse.urlsplit(link).hostname == _HOST and len(wanted) >= 6 and overlap >= 0.6
    ):
        return None
    body = str(((item.get("content") or {}).get("rendered")) or "")
    body = html.unescape(re.sub(r"<[^>]+>", " ", body))
    body = " ".join(body.split())
    title = html.unescape(re.sub(r"<[^>]+>", " ", str((item.get("title") or {}).get("rendered") or "")))
    text = f"{title}\n{body}".strip()
    return text or None


def _search_query(slug: str) -> str:
    # WordPress search matches the headline words, not the full canonical slug.
    return " ".join(slug.split("-")[:6])


def fetch_text(url: str, *, timeout: float = 10.0) -> str | None:
    slug = parse_article(url)
    if slug is None:
        return None
    try:
        raw, status = _get(_EXACT.format(slug=urllib.parse.quote(slug)), timeout)
    except (OSError, ValueError, urllib.error.URLError):
        raw, status = b"", 0
    if status == 200 and raw and len(raw) <= _MAX_BODY:
        try:
            exact = json.loads(raw.decode("utf-8", "replace"))
        except ValueError:
            exact = None
        if isinstance(exact, list) and len(exact) == 1 and isinstance(exact[0], dict):
            return render(exact[0], url)
    try:
        raw, status = _get(_SEARCH.format(query=urllib.parse.quote(_search_query(slug))), timeout)
    except (OSError, ValueError, urllib.error.URLError):
        return None
    if status != 200 or not raw or len(raw) > _MAX_BODY:
        return None
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return None
    if not isinstance(data, list) or not data:
        return None
    candidates = [item for item in data if isinstance(item, dict)]
    if not candidates:
        return None
    wanted = _tokens(urllib.parse.urlsplit(url).path)
    candidate = max(
        candidates,
        key=lambda item: len(wanted & _tokens(str(item.get("title") or "")))
        + len(wanted & _tokens(str(item.get("url") or ""))),
    )
    post_id = candidate.get("id")
    if not isinstance(post_id, int):
        return None
    try:
        raw, status = _get(_POST.format(post_id=post_id), timeout)
    except (OSError, ValueError, urllib.error.URLError):
        return None
    if status != 200 or not raw or len(raw) > _MAX_BODY:
        return None
    try:
        item = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return None
    return render(item, url) if isinstance(item, dict) else None
