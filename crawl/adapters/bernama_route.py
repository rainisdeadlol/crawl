"""Exact Bernama recovery through the canonical numeric-news route."""
from __future__ import annotations

import re
import urllib.error
import urllib.parse
import urllib.request

from crawl.adapters.extract import TrafilaturaExtractPort

_HOSTS = frozenset({"www.bernama.com", "bernama.com"})
_MAX_BODY = 8_000_000


def parse_id(url: str) -> str | None:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if (parts.hostname or "").lower() not in _HOSTS:
        return None
    ids = urllib.parse.parse_qs(parts.query).get("id") or []
    if len(ids) != 1 or not re.fullmatch(r"\d{4,}", ids[0]):
        return None
    return ids[0]


def fetch_text(url: str, *, timeout: float = 15.0) -> str | None:
    news_id = parse_id(url)
    if news_id is None:
        return None
    target = f"https://bernama.com/en/news.php?id={news_id}"
    try:
        req = urllib.request.Request(
            target, headers={"User-Agent": "crawl/0.1 (exact Bernama news ID)", "Accept": "text/html"}
        )
        with urllib.request.urlopen(req, timeout=timeout) as response:
            body = response.read(_MAX_BODY + 1)
            final = str(response.geturl() or target)
            status = int(response.status)
    except (OSError, ValueError, urllib.error.URLError):
        return None
    if status != 200 or not body or len(body) > _MAX_BODY:
        return None
    if final.rstrip("/") != target:
        return None
    text = TrafilaturaExtractPort().extract(body, target).text
    title = re.search(r"<title[^>]*>(.*?)</title>", body.decode("utf-8", "replace"), re.I | re.S)
    if title is not None:
        text = f"{title.group(1)}\n{text}"
    if len(text) < 300 or "BERNAMA" not in text.upper():
        return None
    return text.strip() or None
