"""Small bounded recoveries for content the primary extractor misses.

Every function here is pure except the two that take a fetch callback. All of
them are bounded and none changes the default path for an ordinary HTML page.
"""
from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable
from urllib.parse import urljoin

from lxml import etree

_MAX_ENDPOINTS = 3
_MAX_JSON_BYTES = 256 * 1024
_MAX_ADDED = 8000

_URL_RE = re.compile(r"https?://[^\s\"'<>]+|/[A-Za-z0-9_./?-]+\.json\b")
_OEMBED_TYPES = frozenset({
    "application/json+oembed",
    "application/xml+oembed",
})


def feed_items(body: bytes) -> list[str]:
    """Turn RSS/Atom items into text. Returns [] for HTML or malformed XML."""
    try:
        root = etree.fromstring(body, etree.XMLParser(recover=False, resolve_entities=False))
    except (etree.XMLSyntaxError, ValueError):
        return []
    if root.tag.split("}")[-1].lower() not in ("rss", "feed"):
        return []
    lines: list[str] = []
    for node in root.iter():
        if node.tag.split("}")[-1].lower() not in ("item", "entry"):
            continue
        parts = [
            " ".join((child.text or "").split())
            for child in node
            if child.tag.split("}")[-1].lower() in ("title", "description", "summary", "content")
        ]
        text = " ".join(p for p in parts if p)
        if text:
            lines.append(text[:2000])
        if sum(len(x) for x in lines) >= _MAX_ADDED:
            break
    return lines


def repair_tables(html: str) -> str:
    """Inline <template> bodies and flatten rowspan before extraction."""
    if "<template" not in html.lower() and "rowspan" not in html.lower():
        return html
    try:
        root = etree.HTML(html)
    except (etree.ParserError, ValueError):
        return html
    if root is None:
        return html
    for template in root.xpath("//template"):
        parent = template.getparent()
        if parent is None:
            continue
        for child in list(template):
            template.addprevious(child)
        parent.remove(template)
    for cell in root.xpath("//td[@rowspan]|//th[@rowspan]"):
        try:
            span = int(cell.get("rowspan", "1"))
        except ValueError:
            continue
        if span <= 1:
            continue
        del cell.attrib["rowspan"]
        for _ in range(span - 1):
            clone = etree.Element(cell.tag)
            clone.text = cell.text
            cell.addnext(clone)
    return etree.tostring(root, encoding="unicode")


def endpoint_urls(html: str, base_url: str) -> list[str]:
    """Same-origin JSON endpoints named in inline scripts, capped and deduped."""
    origin = urljoin(base_url, "/")
    found: list[str] = []
    for script in re.findall(r"<script[^>]*>(.*?)</script>", html, re.S | re.I):
        for raw in _URL_RE.findall(script):
            url = urljoin(base_url, raw.strip())
            if url.startswith(origin) and url not in found:
                found.append(url)
            if len(found) >= _MAX_ENDPOINTS:
                return found
    return found


def oembed_url(html: str) -> str:
    """First declared oEmbed endpoint, so any video host works without a domain list."""
    match = re.search(
        r"<link[^>]+rel=[\"']alternate[\"'][^>]*type=[\"'](?:"
        + "|".join(re.escape(t) for t in _OEMBED_TYPES)
        + r")[\"'][^>]*>",
        html,
        re.I,
    )
    if match is None:
        return ""
    href = re.search(r"href=[\"']([^\"']+)[\"']", match.group(0), re.I)
    return href.group(1) if href else ""


def _json_text(payload: bytes) -> str:
    """Pull human-readable fields out of a specialist JSON payload."""
    try:
        data = json.loads(payload[:_MAX_JSON_BYTES])
    except ValueError:
        return ""
    if not isinstance(data, dict):
        return ""
    values = []
    for key in ("title", "text", "body", "name", "description"):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            values.append(value.strip())
    items = data.get("items") or data.get("variants") or []
    if isinstance(items, list):
        for item in items[:5]:
            if isinstance(item, dict):
                values.extend(
                    str(item[k]).strip()
                    for k in ("title", "name", "text")
                    if isinstance(item.get(k), (str, int))
                )
    return " ".join(values)[:_MAX_ADDED]


def specialist(url: str, body: bytes, html: str) -> str:
    """URL-gated specialist payloads that bypass bot-walled HTML."""
    text = ""
    lower = url.lower()
    if lower.endswith(".js") and "/products/" in lower:
        text = _json_text(body)
    if lower.endswith(".rss") or lower.endswith("/feed"):
        text = "\n".join(feed_items(body))
    return text.strip()


async def recover(
    *,
    html: str,
    body: bytes,
    base_url: str,
    fetch: Callable[[str], Awaitable[bytes]],
) -> dict[str, str]:
    """Extra text from feeds, API endpoints, iframes and oEmbed, all bounded."""
    extra: dict[str, str] = {}
    items = feed_items(body)
    if items:
        extra["feed"] = "\n".join(items)
    for url in endpoint_urls(html, base_url):
        try:
            payload = await fetch(url)
        except Exception:
            continue
        decoded = _json_text(payload) or payload[:_MAX_JSON_BYTES].decode(
            "utf-8", "replace"
        )
        if decoded.strip():
            extra.setdefault("api", "")
            extra["api"] = (extra["api"] + "\n" + decoded)[:_MAX_ADDED]
    video = re.search(r"[?&]v=([A-Za-z0-9_-]{6,})", str(base_url))
    if video and "/watch" in str(base_url).lower():
        try:
            payload = await fetch(
                urljoin(base_url, f"/api/timedtext?v={video.group(1)}&lang=en")
            )
        except Exception:
            payload = b""
        transcript = " ".join(re.sub(rb"<[^>]+>", b" ", payload).decode(
            "utf-8", "replace"
        ).split())
        if transcript:
            extra["transcript"] = transcript[:_MAX_ADDED]
    for match in re.findall(r"<iframe[^>]+src=[\"']([^\"']+)[\"']", html, re.I):
        url = urljoin(base_url, match)
        try:
            payload = await fetch(url)
        except Exception:
            continue
        if payload.strip():
            extra.setdefault("iframe", "")
            extra["iframe"] = (extra["iframe"] + "\n" + payload[:_MAX_ADDED].decode("utf-8", "replace"))[:_MAX_ADDED]
    target = oembed_url(html)
    if target:
        try:
            payload = await fetch(urljoin(base_url, target))
        except Exception:
            payload = b""
        if payload.strip():
            extra["oembed"] = payload[:_MAX_ADDED].decode("utf-8", "replace")
    return extra
