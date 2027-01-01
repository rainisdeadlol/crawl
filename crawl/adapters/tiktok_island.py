"""TikTok SSR island extraction from the origin response already fetched."""
from __future__ import annotations

import json
import re

_ISLAND = re.compile(
    r'<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.*?)</script>', re.DOTALL
)
_MAX_CHARS = 200_000


def parse_request(url: str) -> str | None:
    if url in ("https://www.tiktok.com/", "https://tiktok.com/"):
        return ""
    return None


def render(body: bytes, url: str) -> str | None:
    if parse_request(url) is None:
        return None
    match = _ISLAND.search(body.decode("utf-8", "replace"))
    if match is None:
        return None
    try:
        data = json.loads(match.group(1))
    except ValueError:
        return None
    scope = data.get("__DEFAULT_SCOPE__")
    if not isinstance(scope, dict):
        return None
    redirect = scope.get("webapp.browserRedirect-context")
    seo = scope.get("seo.abtest")
    videos = scope.get("webapp.foryou.video")
    if not isinstance(redirect, dict) or redirect.get("originalUrl") != "/":
        return None
    if not isinstance(seo, dict) or not str(seo.get("pageId") or ""):
        return None
    if not isinstance(videos, dict) or not isinstance(videos.get("itemList"), list):
        return None
    text = json.dumps(scope, ensure_ascii=False, separators=(",", ":"))
    if len(text) > _MAX_CHARS:
        text = text[:_MAX_CHARS]
    return text or None
