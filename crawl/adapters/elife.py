"""Exact eLife article recovery through its public article API."""
from __future__ import annotations

import html
import json
import re
import urllib.error
import urllib.parse
import urllib.request

_HOSTS = frozenset({"elifesciences.org", "www.elifesciences.org"})
_API = "https://api.elifesciences.org/articles/{article_id}"
_MAX_BODY = 2_000_000
_PATH = re.compile(r"^/articles/(\d{4,9})/?$")


def parse_article(url: str) -> str | None:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if (parts.hostname or "").lower() not in _HOSTS:
        return None
    match = _PATH.match(urllib.parse.unquote(parts.path))
    return match.group(1) if match else None


def _get(url: str, timeout: float) -> tuple[bytes, int]:
    req = urllib.request.Request(
        url, headers={"User-Agent": "crawl/0.1 (exact eLife API)"}
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read(_MAX_BODY + 1), int(resp.status)


def _plain(value: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", value or "")).split())


def render(data: dict, article_id: str) -> str | None:
    if str(data.get("id") or "") != article_id:
        return None
    title = _plain(str(data.get("title") or ""))
    if not title:
        return None
    lines = [f"<html><head><title>{html.escape(title)}</title></head><body>",
             f"<h1>{html.escape(title)}</h1>"]
    doi = str(data.get("doi") or "")
    if doi:
        lines.append(f"<p>DOI {html.escape(doi)}</p>")
    authors = str(data.get("authorLine") or "")
    if authors:
        lines.append(f"<p>Authors: {html.escape(_plain(authors))}</p>")
    abstract = data.get("abstract") or {}
    if isinstance(abstract, dict):
        abstract = abstract.get("content") or ""
    parts = []
    if isinstance(abstract, list):
        for item in abstract:
            if isinstance(item, dict):
                parts.append(_plain(str(item.get("text") or "")))
            else:
                parts.append(_plain(str(item)))
    else:
        parts.append(_plain(str(abstract)))
    text = " ".join(part for part in parts if part).strip()
    if text:
        lines.append(f"<p>{html.escape(text)}</p>")
    lines.append("</body></html>")
    return "".join(lines)


def fetch_text(url: str, *, timeout: float = 10.0) -> str | None:
    article_id = parse_article(url)
    if article_id is None:
        return None
    try:
        raw, status = _get(_API.format(article_id=article_id), min(timeout, 15.0))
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
    return render(data, article_id)
