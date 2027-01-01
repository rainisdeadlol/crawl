"""TEGNA section-feed route for Akamai-blocked 12news articles."""
from __future__ import annotations

import html
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

_HOST = "www.12news.com"
_MAX_BODY = 512_000
_UA = "crawl/0.1 (exact TEGNA section feed route)"
_UUID = re.compile(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})")


def parse_article(url: str) -> tuple[str, str] | None:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if (parts.hostname or "").lower() != _HOST:
        return None
    match = re.search(r"/article/(.+)/[^/]+/75-([0-9a-f-]{36})/?$", parts.path)
    if match is None:
        return None
    section, uuid = match.group(1), match.group(2)
    if _UUID.fullmatch(uuid) is None:
        return None
    return section, uuid


def feed_candidates(section: str) -> tuple[str, ...]:
    parts = section.split("/")
    paths = ["/".join(parts[:count]) for count in range(len(parts), 0, -1)]
    return tuple("https://www.12news.com/feeds/syndication/rss/" + path for path in paths)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def render(raw: bytes, url: str) -> str | None:
    parsed = parse_article(url)
    if parsed is None:
        return None
    section, uuid = parsed
    # Untrusted feed bytes: reject DTD/entity payloads before stdlib ET expands
    # them (defusedxml is not a repo dependency).
    head = raw[:4096].lower()
    if b"<!doctype" in head or b"<!entity" in head:
        return None
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return None
    target = urllib.parse.urlsplit(url).path.rstrip("/")
    for item in root.iter():
        if _local(item.tag) != "item":
            continue
        link = title = desc = ""
        for child in item:
            name = _local(child.tag)
            if name == "link":
                link = (child.text or "").strip()
            elif name == "title":
                title = html.unescape((child.text or "").strip())
            elif name == "description":
                desc = html.unescape((child.text or "").strip())
        if uuid not in link or not title or not desc:
            continue
        if urllib.parse.urlsplit(link).path.rstrip("/") != target:
            continue
        rendered = (
            "<!DOCTYPE html><html><head><meta charset=\"utf-8\"><title>"
            + html.escape(title)
            + "</title></head><body><h1>"
            + html.escape(title)
            + "</h1><p>"
            + html.escape(desc)
            + "</p></body></html>"
        )
        return rendered
    return None


def fetch_text(url: str, *, timeout: float = 10.0) -> str | None:
    parsed = parse_article(url)
    if parsed is None:
        return None
    per_feed = max(1.0, timeout / 3)
    for feed in feed_candidates(parsed[0])[:3]:
        try:
            req = urllib.request.Request(
                feed, headers={"User-Agent": _UA, "Accept": "application/rss+xml, application/xml"}
            )
            with urllib.request.urlopen(req, timeout=per_feed) as response:
                raw, status = response.read(_MAX_BODY + 1), int(response.status)
        except (OSError, ValueError, urllib.error.URLError):
            continue
        if status != 200 or not raw or len(raw) > _MAX_BODY:
            continue
        text = render(raw, url)
        if text:
            return text
    return None
