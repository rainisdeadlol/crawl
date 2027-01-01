"""Unapplied candidate: recent news-article recovery from publisher RSS.

Covers nytimes.com, www.kxan.com and www.12news.com. All three block this
egress on article paths and none offers a key-free full-text API, but each
publishes an official RSS feed whose items carry the exact article URL.

Route (live-proven 2026-11-23, this egress):
    GET <feed> -> exact <link> match -> return item title + description HTML

What this buys: for an article still in the feed window (21-40 items, built
2026-11-23) the pipeline gets a real title and a 40-360 char publisher summary
instead of a wall. It does NOT buy the article body; the Wayback ladder still
owns full text, and completeness should read partial for summary-only rows.

No key, no cookie, stdlib only. _get is the network seam for offline tests.

Contract: fetch_text(url) returns summary HTML for an exact feed item, or
None. Never raises for bad input, bad payloads or network failures.

Shortcut limits:
- feeds are the three home/section feeds below; subsection feeds and older
  articles are not attempted (the item is gone from the feed, so Wayback).
- summary only, 512 KB cap; a feed item whose description is empty returns
  None rather than a title-only win.
"""
from __future__ import annotations

import html
import re
import urllib.error
import urllib.parse
import xml.etree.ElementTree as ET

from crawl._internal import plain_http

_MAX_BODY = 512_000


def feed_for(url: str) -> str | None:
    """Official feed URL for the host of ``url``, else None."""
    feeds = {
        "www.nytimes.com": "https://rss.nytimes.com/services/xml/rss/nyt/HomePage.xml",
        "www.kxan.com": "https://www.kxan.com/feed/",
        "www.12news.com": "https://www.12news.com/feeds/syndication/rss/news",
        "www.cbo.gov": "https://www.cbo.gov/publications/all/rss.xml",
    }
    try:
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
    except ValueError:
        return None
    return feeds.get(host)


def _normalize(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    return (parts.hostname or "").lower() + urllib.parse.unquote(parts.path).rstrip("/")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def pick_item(root: ET.Element, target_url: str) -> ET.Element | None:
    """The feed item whose link is the requested URL, exactly."""
    target = _normalize(target_url)
    for elem in root.iter():
        if _local(elem.tag) != "item":
            continue
        link = ""
        title = ""
        desc = ""
        for child in elem:
            name = _local(child.tag)
            if name == "link":
                link = (child.text or "").strip()
            elif name == "title":
                title = (child.text or "").strip()
            elif name == "description":
                desc = (child.text or "").strip()
        if link and _normalize(link) == target:
            return elem if title and desc else None
    return None


def _cdata_text(text: str) -> str:
    text = re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", text, flags=re.S)
    return html.unescape(text).strip()


_get = plain_http.getter("application/rss+xml, application/xml", "crawl/0.1", _MAX_BODY)


def fetch_text(url: str, *, timeout: float = 10.0) -> str | None:
    """Summary HTML for an exact feed item, or None. Never raises."""
    feed = feed_for(url)
    if feed is None:
        return None
    try:
        raw, status = _get(feed, timeout)
    except (OSError, ValueError, ET.ParseError, urllib.error.URLError):
        return None
    if status != 200 or not raw or len(raw) > _MAX_BODY:
        return None
    # Feeds are untrusted network bytes; reject DTD/entity payloads before
    # stdlib ET expands them (defusedxml is not a repo dependency).
    head = raw[:4096].lower()
    if b"<!doctype" in head or b"<!entity" in head:
        return None
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return None
    item = pick_item(root, url)
    if item is None:
        return None
    title = desc = ""
    for child in item:
        name = _local(child.tag)
        if name == "title":
            title = _cdata_text(child.text or "")
        elif name == "description":
            desc = _cdata_text(child.text or "")
    if not title or not desc:
        return None
    return (
        "<!DOCTYPE html><html><head><meta charset=\"utf-8\"><title>"
        + html.escape(title)
        + "</title></head><body><h1>"
        + html.escape(title)
        + "</h1><p>"
        + html.escape(desc)
        + "</p></body></html>"
    )
