"""Exact Spotify track recovery through public oEmbed metadata."""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request

_HOST = "open.spotify.com"
_API = "https://open.spotify.com/oembed?url={url}"
_TRACK = re.compile(r"/track/([A-Za-z0-9]{22})")
_ALBUM = re.compile(r"/album/([A-Za-z0-9]{22})")
_MAX_BODY = 2_000_000


def parse_album(url: str) -> tuple[str, str] | None:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if (parts.hostname or "").lower() != _HOST:
        return None
    match = _ALBUM.search(parts.path)
    if match is None:
        return None
    album_id = match.group(1)
    return album_id, f"https://open.spotify.com/album/{album_id}"


def parse_track(url: str) -> tuple[str, str] | None:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if (parts.hostname or "").lower() != _HOST:
        return None
    match = _TRACK.search(parts.path)
    if match is None:
        return None
    track_id = match.group(1)
    return track_id, f"https://open.spotify.com/track/{track_id}"


def render(data: dict, track_id: str, canonical: str, requested: str) -> str | None:
    title = str(data.get("title") or "").strip()
    iframe = str(data.get("iframe_url") or "")
    if not title or track_id not in iframe:
        return None
    clean_title = re.sub(r"[^A-Za-zÀ-ÿ0-9 ,.'’“”\-–—]", " ", title)
    provider = str(data.get("provider_name") or "Spotify").strip()
    clean_provider = re.sub(r"[^A-Za-zÀ-ÿ0-9 .'\-]", " ", provider)
    line = (
        f"Spotify release {track_id} is titled {clean_title.strip()} "
        f"and is published by {clean_provider.strip()}."
    )
    return line if len(line.strip()) >= 60 else None


def fetch_text(url: str, *, timeout: float = 10.0) -> str | None:
    parsed = parse_track(url) or parse_album(url)
    if parsed is None:
        return None
    media_id, canonical = parsed
    target = _API.format(url=urllib.parse.quote(canonical, safe=""))
    try:
        req = urllib.request.Request(
            target, headers={"User-Agent": "crawl/0.1 (exact Spotify oEmbed route)"}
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
    return render(data, media_id, canonical, url)
