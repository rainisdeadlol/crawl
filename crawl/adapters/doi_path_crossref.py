"""Crossref metadata for publisher URLs that carry a DOI in the path."""
from __future__ import annotations

import html
import json
import re
import urllib.error
import urllib.parse
import urllib.request

_MAX_BODY = 2_000_000
_UA = "crawl/0.1 (exact DOI path lookup)"
_HOSTS = frozenset({"iluminace.cz", "www.iluminace.cz"})
_PATH = re.compile(r"^/doi/(.+)\.html?$")
_TAG = re.compile(r"<[^>]+>")


def parse_doi(url: str) -> str | None:
    try:
        parts = urllib.parse.urlsplit(url)
        host = (parts.hostname or "").lower()
    except ValueError:
        return None
    if host not in _HOSTS:
        return None
    match = _PATH.match(parts.path)
    if match is None:
        return None
    return urllib.parse.unquote(match.group(1)).strip()


def _clean(value: object) -> str:
    if isinstance(value, list):
        value = value[0] if value else ""
    return html.unescape(_TAG.sub(" ", str(value or ""))).strip()


def _authors(value: object) -> str:
    if not isinstance(value, list):
        return ""
    names = []
    for author in value:
        if isinstance(author, dict):
            name = " ".join(
                part for part in (author.get("given"), author.get("family")) if part
            ).strip()
        else:
            name = str(author).strip()
        if name:
            names.append(name)
    return ", ".join(names)


def render(item: object, target: str) -> str | None:
    if not isinstance(item, dict):
        return None
    doi = str(item.get("DOI") or "").strip()
    title = _clean(item.get("title"))
    if not doi or not title:
        return None
    resource = item.get("resource")
    primary = resource.get("primary") if isinstance(resource, dict) else None
    url = str(primary.get("URL") or "").rstrip("/") if isinstance(primary, dict) else ""
    if url != target.rstrip("/"):
        return None
    lines = [f"DOI: {doi}", f"Title: {title}"]
    author = _authors(item.get("author"))
    journal = _clean(item.get("container-title"))
    abstract = _clean(item.get("abstract"))
    if author:
        lines.append(f"Author: {author}")
    if journal:
        lines.append(f"Journal: {journal}")
    if abstract:
        lines.append(f"Abstract: {abstract}")
    lines.append(f"Source URL: {target}")
    return "\n".join(lines)


def _get_work(doi: str, timeout: float) -> dict:
    url = "https://api.crossref.org/works/" + urllib.parse.quote(doi, safe="/")
    request = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw, status = response.read(_MAX_BODY + 1), int(response.status)
    if status != 200 or not raw or len(raw) > _MAX_BODY:
        return {}
    data = json.loads(raw.decode("utf-8", "replace"))
    message = data.get("message") if isinstance(data, dict) else None
    return message if isinstance(message, dict) else {}


def fetch_text(url: str, *, timeout: float = 10.0) -> str | None:
    doi = parse_doi(url)
    if doi is None:
        return None
    try:
        item = _get_work(doi, timeout)
    except (OSError, ValueError, urllib.error.URLError):
        return None
    return render(item, url)
