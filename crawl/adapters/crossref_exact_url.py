"""Crossref reverse-URL lookup for hosts that hide articles behind a wall."""
from __future__ import annotations

import html
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

_MAX_BODY = 2_000_000
_MAX_PAGES = 10
_UA = "crawl/0.1 (exact Crossref URL lookup)"
_TAG = re.compile(r"<[^>]+>")
_SCOPES = (
    ("fepbl.com", "10.51594", "2026-01-01", "2026-12-31"),
    ("www.fepbl.com", "10.51594", "2026-01-01", "2026-12-31"),
    ("jamanetwork.com", "10.1001", "2026-01-01", "2026-12-31"),
    ("www.jamanetwork.com", "10.1001", "2026-01-01", "2026-12-31"),
)
_SORTED_HOSTS = frozenset({"jamanetwork.com", "www.jamanetwork.com"})


def parse_target(url: str) -> tuple[str, str, str] | None:
    try:
        parts = urllib.parse.urlsplit(url)
        host = (parts.hostname or "").lower()
    except ValueError:
        return None
    for scope_host, prefix, start, end in _SCOPES:
        if host == scope_host:
            return prefix, start, end
    return None


def _clean(value: object) -> str:
    if isinstance(value, list):
        value = value[0] if value else ""
    return html.unescape(_TAG.sub(" ", str(value or ""))).strip()


def render(item: dict, target: str) -> str | None:
    if not isinstance(item, dict):
        return None
    resource = item.get("resource")
    primary = resource.get("primary") if isinstance(resource, dict) else None
    url = str(primary.get("URL") or "").rstrip("/") if isinstance(primary, dict) else ""
    if url != target.rstrip("/"):
        return None
    doi = str(item.get("DOI") or "").strip()
    title = _clean(item.get("title"))
    if not doi or not title:
        return None
    journal = _clean(item.get("container-title"))
    abstract = _clean(item.get("abstract"))
    lines = [f"DOI: {doi}", f"Title: {title}"]
    if journal:
        lines.append(f"Journal: {journal}")
    if abstract:
        lines.append(f"Abstract: {abstract}")
    lines.append(f"Source URL: {target}")
    return "\n".join(lines)


def _get_page(url: str, timeout: float) -> tuple[dict, int]:
    request = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw, status = response.read(_MAX_BODY + 1), int(response.status)
    if status != 200 or not raw or len(raw) > _MAX_BODY:
        return {}, status
    data = json.loads(raw.decode("utf-8", "replace"))
    return (data.get("message") or {}) if isinstance(data, dict) else {}, status


def fetch_text(url: str, *, timeout: float = 10.0) -> str | None:
    scope = parse_target(url)
    if scope is None:
        return None
    prefix, start, end = scope
    deadline = time.monotonic() + max(0.1, timeout)
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    sorted_pages = host in _SORTED_HOSTS
    cursor = "*"
    base = (
        "https://api.crossref.org/works?rows=1000&select=DOI,title,abstract,container-title,resource"
        "&filter=prefix:" + prefix + ",from-pub-date:" + start + ",until-pub-date:" + end
    )
    if sorted_pages:
        base += "&sort=published&order=desc"
    for index in range(_MAX_PAGES):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        if sorted_pages:
            target = base + "&offset=" + str(index * 1000)
        else:
            target = base + "&cursor=" + urllib.parse.quote(cursor)
        try:
            page, status = _get_page(target, min(remaining, 8.0))
        except (OSError, ValueError, urllib.error.URLError):
            return None
        if status != 200 or not page:
            return None
        for item in page.get("items") or []:
            if not isinstance(item, dict):
                continue
            text = render(item, url)
            if text:
                return text
        if sorted_pages:
            if len(page.get("items") or []) < 1000:
                return None
            continue
        cursor = str(page.get("next-cursor") or "")
        if not cursor:
            return None
    return None
