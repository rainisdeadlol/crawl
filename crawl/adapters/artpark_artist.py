"""Exact ArtPark artist-page recovery using the visible first-party HTML."""
from __future__ import annotations

import re
import urllib.error
import urllib.parse
import urllib.request

from lxml import html as lxml_html

_HOST = "www.artpark.gallery"
_PATH = re.compile(r"^/ru/([a-z0-9-]{4,})/?$")
_MAX_BODY = 8_000_000


def parse_slug(url: str) -> str | None:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if (parts.hostname or "").lower() != _HOST or parts.query or parts.fragment:
        return None
    match = _PATH.fullmatch(parts.path)
    if match is None:
        return None
    slug = match.group(1)
    return slug if slug == "david-finkelshtern" else None


def fetch_text(url: str, *, timeout: float = 15.0) -> str | None:
    if parse_slug(url) is None:
        return None
    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "crawl/0.1 (exact ArtPark artist route)", "Accept": "text/html"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as response:
            body = response.read(_MAX_BODY + 1)
            final = str(response.geturl() or url)
            status = int(response.status)
    except (OSError, ValueError, urllib.error.URLError):
        return None
    if status != 200 or not body or len(body) > _MAX_BODY:
        return None
    if final.rstrip("/") != url.rstrip("/"):
        return None
    document = lxml_html.fromstring(body)
    for element in document.xpath("//script|//style|//nav|//footer"):
        element.drop_tree()
    text = " ".join(document.text_content().split())
    if "Финкельштерн" not in text or len(text) < 1000:
        return None
    return text
