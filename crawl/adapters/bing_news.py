"""Bing News RSS snippets from the public index.

Third-party, snippet-only, opportunistic. Never an article body and never
archived content. A walled page is credited only when an RSS item's decoded
origin URL exactly matches the requested host and path, and the item carries
a substantive description beyond its own title.
"""
from __future__ import annotations

import html
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

_MAX_BODY = 512_000
_MIN_SNIPPET = 100
_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
_GENERIC = frozenset("""
article articles news story stories item items view index page pages post
posts opinion section sections tag tags category author authors node content
detail details position positions job jobs product products topic topics
question questions entry entries publication publications abstract full
download file files amp video videos live blog blogs press release releases
search list all latest breaking local national world us usa politics business
technology tech sports entertainment lifestyle health science weather traffic
crime education government editorial reviews review photos gallery galleries
watch read more
""".split())


def _normalize(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    return (parts.hostname or "").lower() + urllib.parse.unquote(parts.path).rstrip("/")


def query_for(url: str) -> str | None:
    """Slug query from a page URL, or None for opaque or generic paths."""
    try:
        segs = [urllib.parse.unquote(s) for s in urllib.parse.urlsplit(url).path.split("/") if s]
    except ValueError:
        return None
    if not segs:
        return None
    slug = segs[-1]
    if re.fullmatch(r"\d+", slug) or (
        re.fullmatch(r"[0-9a-fA-F-]{12,}", slug) and not re.search(r"[g-zG-Z]", slug)
    ):
        if len(segs) < 2:
            return None
        slug = segs[-2]
    slug = re.sub(r"\.(?:html?|php|aspx?)$", "", slug, flags=re.I)
    if len(slug) < 8 or not re.search(r"[a-z]{3}", slug, flags=re.I):
        return None
    if slug.lower() in _GENERIC:
        return None
    return slug[:160]


def _origin_of(link: str) -> str:
    value = html.unescape(link).strip()
    try:
        parts = urllib.parse.urlsplit(value)
    except ValueError:
        return ""
    if (parts.hostname or "").lower() == "bing.com" and "/apiclick" in parts.path:
        query = urllib.parse.parse_qs(parts.query)
        value = (query.get("url") or query.get("u") or [""])[0]
    return value


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _plain(value: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", value or "")).split())


def _get(url: str, timeout: float) -> tuple[bytes, int]:
    req = urllib.request.Request(
        url, headers={"Accept": "application/rss+xml, application/xml", "User-Agent": _UA}
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read(_MAX_BODY + 1), int(resp.status)


def fetch_text(url: str, *, timeout: float = 10.0) -> str | None:
    """Snippet HTML for the exact requested page, or None. Never raises."""
    query = query_for(url)
    if query is None:
        return None
    feed = "https://www.bing.com/news/search?" + urllib.parse.urlencode(
        {"q": query, "format": "rss"}
    )
    try:
        raw, status = _get(feed, min(timeout, 10.0))
    except (OSError, ValueError, urllib.error.URLError):
        return None
    if status != 200 or not raw or len(raw) > _MAX_BODY:
        return None
    head = raw[:4096].lower()
    if b"<!doctype" in head or b"<!entity" in head:
        return None
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return None
    target = _normalize(url)
    for item in root.iter():
        if _local(item.tag) != "item":
            continue
        title = link = description = ""
        for child in item:
            name = _local(child.tag)
            if name == "title":
                title = _plain(child.text or "")
            elif name == "link":
                link = (child.text or "").strip()
            elif name == "description":
                description = _plain(child.text or "")
        origin = _origin_of(link)
        if not origin or (urllib.parse.urlsplit(origin).hostname or "").lower() == "bing.com":
            continue
        if _normalize(origin) != target:
            continue
        residual = description.replace(title, "").strip()
        if title and len(residual) >= _MIN_SNIPPET:
            return (
                '<!DOCTYPE html><html><head><meta charset="utf-8"><title>'
                + html.escape(title)
                + "</title></head><body><h1>"
                + html.escape(title)
                + "</h1><p>"
                + html.escape(description)
                + "</p></body></html>"
            )
    return None
