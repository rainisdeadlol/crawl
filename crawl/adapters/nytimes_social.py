"""Exact NYT article recovery through the publisher's public social-card HTML."""
from __future__ import annotations

import re
import urllib.error
import urllib.parse
import urllib.request

from crawl.adapters.extract import TrafilaturaExtractPort

_HOSTS = frozenset({"www.nytimes.com", "nytimes.com"})
_UA = "Twitterbot/1.0"
_MAX_BODY = 8_000_000
_CANONICAL = re.compile(
    r'<link[^>]+rel=["\']canonical["\'][^>]+href=["\']([^"\']+)["\']', re.I
)
_OG_URL = re.compile(
    r'<meta[^>]+property=["\']og:url["\'][^>]+content=["\']([^"\']+)["\']', re.I
)
_OG_TITLE = re.compile(
    r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']', re.I
)
_TITLE_STOP = frozenset({"about", "after", "before", "latest", "movie", "news", "story", "their", "there", "these", "video", "world"})


def parse_article(url: str) -> str | None:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if (parts.hostname or "").lower() not in _HOSTS or parts.query or parts.fragment:
        return None
    if not parts.path.endswith(".html") or len(parts.path) < 20:
        return None
    return parts.path


def _identity_matches(url: str, body: bytes, final_url: str) -> bool:
    raw = body.decode("utf-8", "replace")
    canonical_match = _CANONICAL.search(raw)
    og_match = _OG_URL.search(raw)
    if canonical_match is None or og_match is None:
        return False
    canonical = urllib.parse.urljoin(final_url, canonical_match.group(1)).rstrip("/")
    og = urllib.parse.urljoin(final_url, og_match.group(1)).rstrip("/")
    if canonical != final_url.rstrip("/") or og != final_url.rstrip("/"):
        return False
    if final_url.rstrip("/") == url.rstrip("/"):
        return True
    requested = urllib.parse.urlsplit(url)
    final = urllib.parse.urlsplit(final_url)
    if (requested.hostname or "").lower() not in _HOSTS:
        return False
    if (final.hostname or "").lower() not in _HOSTS:
        return False
    title_match = _OG_TITLE.search(raw)
    if title_match is None:
        return False
    title = title_match.group(1).lower()
    tokens = [
        token
        for token in re.split(r"[-_./]+", requested.path.lower())
        if len(token) >= 4 and token.isalpha() and token not in _TITLE_STOP
    ]
    return sum(token in title for token in tokens) >= 3


def fetch_text(url: str, *, timeout: float = 15.0) -> str | None:
    if parse_article(url) is None:
        return None
    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": _UA, "Accept": "text/html", "Cache-Control": "no-cache"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as response:
            body = response.read(_MAX_BODY + 1)
            final = str(response.geturl() or url)
            status = int(response.status)
    except (OSError, ValueError, urllib.error.URLError):
        return None
    if status != 200 or not body or len(body) > _MAX_BODY:
        return None
    if not _identity_matches(url, body, final):
        return None
    text = TrafilaturaExtractPort().extract(body, url).text
    title_match = _OG_TITLE.search(body.decode("utf-8", "replace"))
    if title_match is not None:
        text = f"{title_match.group(1)}\n{text}"
    return text.strip() or None
