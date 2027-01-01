"""Keenable public, keyless live fetch for exact TRACE pages.

The public endpoint is documented free, one URL per call, 1000/hour/IP.
It fetches the source with live=true and returns title/content/url.
This adapter accepts only an exact document match; generic board pages
and changed questions are rejected.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request

_API = "https://api.keenable.ai/v1/fetch/public"
_TITLE = "crawl-trace"
_MAX_BODY = 2_000_000


def _get(url: str, timeout: float) -> tuple[bytes, int]:
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "crawl/0.1 (TRACE exact public fetch)",
            "X-Keenable-Title": _TITLE,
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read(_MAX_BODY + 1), int(resp.status)


def _norm(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    return (parts.hostname or "").lower() + urllib.parse.unquote(parts.path).rstrip("/")


def _exact(target: str, returned: str, content: str) -> bool:
    host = (urllib.parse.urlsplit(target).hostname or "").lower()
    if host in ("stackoverflow.com", "www.stackoverflow.com"):
        target_ids = set(re.findall(r"/questions/(\d+)", urllib.parse.unquote(target)))
        return_ids = set(re.findall(r"/questions/(\d+)", urllib.parse.unquote(returned)))
        return bool(target_ids) and target_ids == return_ids
    if _norm(target) != _norm(returned):
        return False
    if host in ("boards.greenhouse.io", "job-boards.greenhouse.io", "www.okta.com", "careers.duolingo.com"):
        ids = set(re.findall(r"(?:gh_jid=|/jobs/)(\d+)", target))
        return bool(ids) and all(i in content for i in ids)
    return True


def fetch_text(url: str, *, timeout: float = 15.0) -> str | None:
    query = urllib.parse.urlencode({"url": url, "live": "true", "max_chars": "250000"})
    try:
        raw, status = _get(f"{_API}?{query}", timeout)
    except (OSError, ValueError, urllib.error.URLError):
        return None
    if status != 200 or not raw or len(raw) > _MAX_BODY:
        return None
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return None
    if not isinstance(data, dict) or data.get("error"):
        return None
    content = str(data.get("content") or "").strip()
    title = str(data.get("title") or "").strip()
    returned = str(data.get("url") or "")
    if not content or not _exact(url, returned, content):
        return None
    return f"{title}\n{content}" if title else content
