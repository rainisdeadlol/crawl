"""Exact silive.com recovery through its own Arc content API."""
from __future__ import annotations

import html
import json
import re
import urllib.error
import urllib.parse
import urllib.request

_HOST = "www.silive.com"
_API = "https://www.silive.com/pf/api/v3/content/fetch/content-api"
_MAX_BODY = 2_000_000
_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def parse_path(url: str) -> str | None:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if (parts.hostname or "").lower() != _HOST or parts.query or parts.fragment:
        return None
    if not parts.path.startswith("/politics/") or not parts.path.endswith(".html"):
        return None
    return parts.path


def _strip(value: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", html.unescape(value or "")).split())


def render(data: dict, url: str) -> str | None:
    path = parse_path(url)
    if path is None or not isinstance(data, dict):
        return None
    if str(data.get("website_url") or "") != path or str(data.get("canonical_url") or "") != path:
        return None
    if str(data.get("type") or "") != "story":
        return None
    headlines = data.get("headlines")
    title = _strip(str(headlines.get("basic") or "")) if isinstance(headlines, dict) else ""
    if not title:
        return None
    paragraphs = []
    for element in data.get("content_elements") or []:
        if not isinstance(element, dict) or element.get("type") != "text":
            continue
        text = _strip(str(element.get("content") or ""))
        if text:
            paragraphs.append(text)
    if len(paragraphs) < 3:
        return None
    rendered = (
        "<!DOCTYPE html><html><head><meta charset=\"utf-8\"><title>"
        + html.escape(title)
        + "</title></head><body><article><h1>"
        + html.escape(title)
        + "</h1>"
        + "".join("<p>" + html.escape(paragraph) + "</p>" for paragraph in paragraphs)
        + "</article></body></html>"
    )
    return rendered


def fetch_text(url: str, *, timeout: float = 15.0) -> str | None:
    path = parse_path(url)
    if path is None:
        return None
    query = json.dumps({"website_url": path}, separators=(",", ":"))
    target = _API + "?query=" + urllib.parse.quote(query, safe="")
    try:
        req = urllib.request.Request(
            target, headers={"User-Agent": _UA, "Accept": "application/json"}
        )
        with urllib.request.urlopen(req, timeout=timeout) as response:
            raw, status = response.read(_MAX_BODY + 1), int(response.status)
    except (OSError, ValueError, urllib.error.URLError):
        return None
    if status != 200 or not raw or len(raw) > _MAX_BODY:
        return None
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return None
    return render(data, url)
