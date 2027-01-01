"""Keyless Firecrawl v2 scrape for exact fresh pages.

No Authorization header. Only fresh misses with an origin status of 200
and an exact source URL are accepted. Error pages returned as markdown
are rejected.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request

_API = "https://api.firecrawl.dev/v2/scrape"
_MAX_BODY = 3_000_000


def _get(url: str, payload: bytes, timeout: float) -> tuple[bytes, int]:
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json", "Accept": "application/json",
                 "User-Agent": "crawl/0.1 (keyless exact fetch)"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read(_MAX_BODY + 1), int(resp.status)


def _norm(url: str) -> str:
    p = urllib.parse.urlsplit(url)
    return (p.hostname or "").lower() + urllib.parse.unquote(p.path).rstrip("/")


def _exact(target: str, returned: str, content: str) -> bool:
    host = (urllib.parse.urlsplit(target).hostname or "").lower()
    if host in ("stackoverflow.com", "www.stackoverflow.com"):
        a = set(re.findall(r"/questions/(\d+)", urllib.parse.unquote(target)))
        b = set(re.findall(r"/questions/(\d+)", urllib.parse.unquote(returned)))
        return bool(a) and a == b
    if _norm(target) != _norm(returned):
        return False
    if host in ("boards.greenhouse.io", "job-boards.greenhouse.io", "www.okta.com", "careers.duolingo.com"):
        ids = set(re.findall(r"(?:gh_jid=|/jobs/)(\d+)", target))
        return bool(ids) and all(i in content for i in ids)
    return True


def fetch_text(url: str, *, timeout: float = 20.0) -> str | None:
    payload = json.dumps({"url": url, "formats": ["markdown"], "onlyMainContent": True}).encode()
    try:
        raw, status = _get(_API, payload, timeout)
    except (OSError, ValueError, urllib.error.URLError):
        return None
    if status != 200 or not raw or len(raw) > _MAX_BODY:
        return None
    try:
        body = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return None
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, dict):
        return None
    meta = data.get("metadata") or {}
    if not isinstance(meta, dict):
        return None
    if meta.get("statusCode") != 200 or meta.get("cacheState") != "miss":
        return None
    content = str(data.get("markdown") or "").strip()
    returned = str(meta.get("sourceURL") or meta.get("url") or "")
    title = str(meta.get("title") or "").strip()
    if not content or not _exact(url, returned, content):
        return None
    return f"{title}\n{content}" if title else content
