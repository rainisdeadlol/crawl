"""First-party NPR text route for story pages behind transport failures.

The canonical ``www.npr.org`` story URL sometimes times out from this egress.
NPR's own ``text.npr.org`` host serves the same story by its numeric story ID.
The adapter accepts only an exact ID parsed from the requested URL, checks the
final URL and rendered body for that ID, and returns an HTML document so the
existing extractor and judge see prose, not a bare API envelope.
"""
from __future__ import annotations

import html
import re
import urllib.error
import urllib.parse
import urllib.request

_MAX_BODY = 2_000_000
_HOSTS = frozenset({"www.npr.org", "npr.org"})
_ID = re.compile(r"/((?:nx|g)-s1-\d{6,9})(?:/|$)")
_TAG = re.compile(r"<[^>]+>")
_TITLE = re.compile(r"<title\b[^>]*>(.*?)</title>", re.I | re.S)
_PARA = re.compile(r"<p\b[^>]*>(.*?)</p>", re.I | re.S)


def parse_story(url: str) -> str | None:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if (parts.hostname or "").lower() not in _HOSTS:
        return None
    match = _ID.search(parts.path)
    return match.group(1) if match else None


def _clean(fragment: str) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", fragment)).split())


def render(raw: bytes, story_id: str) -> str | None:
    text = raw.decode("utf-8", "replace")
    if story_id not in text:
        return None
    title_match = _TITLE.search(text)
    title = _clean(title_match.group(1)) if title_match else ""
    paragraphs = [_clean(item) for item in _PARA.findall(text)]
    paragraphs = [item for item in paragraphs if len(item) > 40]
    if not title or not paragraphs or sum(len(item) for item in paragraphs) < 400:
        return None
    body = "".join(f"<p>{html.escape(item)}</p>" for item in paragraphs[:200])
    return (
        "<!DOCTYPE html><html><head><meta charset=\"utf-8\"><title>"
        + html.escape(title)
        + f"</title></head><body><article><h1>{html.escape(title)}</h1>"
        + f"<p>Story ID: {html.escape(story_id)}.</p>{body}</article></body></html>"
    )


def _get(url: str, timeout: float) -> tuple[bytes, str, int]:
    request = urllib.request.Request(
        url, headers={"User-Agent": "crawl/0.1 (NPR text route)"}
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw, status = response.read(_MAX_BODY + 1), int(response.status)
        return raw, str(response.geturl()), status


def fetch_text(url: str, *, timeout: float = 10.0) -> str | None:
    story_id = parse_story(url)
    if story_id is None:
        return None
    try:
        raw, final_url, status = _get(f"https://text.npr.org/{story_id}", timeout)
    except (OSError, ValueError, urllib.error.URLError):
        return None
    if status != 200 or not raw or len(raw) > _MAX_BODY:
        return None
    if story_id not in final_url and story_id not in raw[:4096].decode("utf-8", "replace"):
        return None
    return render(raw, story_id)
