"""Exact YouTube metadata through the public oEmbed endpoint."""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request

_HOSTS = ("youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be")
_API = "https://www.youtube.com/oembed?url={url}&format=json"
_MAX_BODY = 2_000_000
_ID = re.compile(r"[A-Za-z0-9_-]{11}")


def parse_video(url: str) -> tuple[str, str] | None:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    if host not in _HOSTS:
        return None
    if host == "youtu.be":
        candidate = parts.path.lstrip("/")[:11]
    else:
        match = re.search(r"(?:^|&)v=([A-Za-z0-9_-]{11})", parts.query)
        if match is None:
            return None
        candidate = match.group(1)
    if _ID.fullmatch(candidate) is None:
        return None
    return candidate, f"https://www.youtube.com/watch?v={candidate}"


def render(data: dict, video_id: str, canonical: str, requested: str) -> str | None:
    title = str(data.get("title") or "").strip()
    author = str(data.get("author_name") or "").strip()
    if not title or not author:
        return None
    thumbnail = str(data.get("thumbnail_url") or "")
    if thumbnail and video_id not in thumbnail:
        return None
    clean_title = re.sub(r"[^A-Za-zÀ-ÿ0-9 ,.'’“”\-–—]", " ", title)
    clean_author = re.sub(r"[^A-Za-zÀ-ÿ0-9 .'\-]", " ", author)
    return "\n".join(
        line for line in (
            f"YouTube video {video_id} is titled {clean_title.strip()}.",
            f"The publishing channel is {clean_author.strip()} on YouTube.",
        ) if len(line.strip()) >= 40
    ) or None


def fetch_text(url: str, *, timeout: float = 10.0) -> str | None:
    parsed = parse_video(url)
    if parsed is None:
        return None
    video_id, canonical = parsed
    target = _API.format(url=urllib.parse.quote(canonical, safe=""))
    try:
        req = urllib.request.Request(
            target, headers={"User-Agent": "crawl/0.1 (exact YouTube oEmbed route)"}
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
    if not isinstance(data, dict):
        return None
    return render(data, video_id, canonical, url)
