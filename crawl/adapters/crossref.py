"""Crossref recovery for exact DOI URLs.

Public, keyless endpoint: ``https://api.crossref.org/works/{doi}``. The DOI is
taken from the requested URL and must equal the DOI in the Crossref record.
Only title, authors and abstract are rendered; no page content is invented.
"""
from __future__ import annotations

import html
import json
import re
import urllib.error
import urllib.parse

from crawl._internal import plain_http

_API = "https://api.crossref.org/works/{doi}"
_MAX_BODY = 2_000_000
_DOI_RE = re.compile(r"10\.\d{4,9}/\S+")


def _doi_from_query(url: str) -> str:
    try:
        query_text = urllib.parse.urlsplit(url).query
        query = urllib.parse.parse_qs(query_text)
    except ValueError:
        return ""
    for key in ("doi", "id"):
        for value in query.get(key, []):
            candidate = _clean(value)
            if candidate:
                return candidate
    if query_text and "=" not in query_text:
        return _clean(query_text)
    return ""


def _clean(value: str) -> str:
    candidate = urllib.parse.unquote(value).strip().rstrip(".,);")
    if candidate.lower().endswith(".full"):
        candidate = candidate[:-5]
    match = _DOI_RE.match(candidate)
    return match.group(0).rstrip(".,);") if match else ""


def parse_doi(url: str) -> str | None:
    """Return the exact DOI named by ``url``, or None."""
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    query_doi = _doi_from_query(url)
    if query_doi:
        return query_doi
    path = urllib.parse.unquote(parts.path)
    match = _DOI_RE.search(path)
    if match is None:
        return None
    return _clean(match.group(0)) or None


def _candidates(url: str) -> list[str]:
    """URL-derived DOI prefixes; every one must be confirmed by Crossref."""
    parsed = parse_doi(url)
    if parsed is None:
        return []
    out = [parsed]
    while "/" in out[-1]:
        shorter = out[-1].rsplit("/", 1)[0]
        if "/" not in shorter:
            break
        out.append(shorter)
    return out[:6]


_get = plain_http.getter("application/json", "crawl/0.1 (exact Crossref DOI route)", _MAX_BODY)


def _strip(value: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", html.unescape(value or "")).split())


def render(work: dict, doi: str) -> str | None:
    found = str(work.get("DOI") or "").strip()
    if found.lower() != doi.lower():
        return None
    titles = work.get("title")
    title = _strip(str(titles[0])) if isinstance(titles, list) and titles else ""
    if not title:
        return None
    authors = []
    for author in work.get("author") or []:
        if not isinstance(author, dict):
            continue
        name = _strip(str(author.get("name") or ""))
        if not name:
            name = " ".join(
                _strip(str(author.get(key) or ""))
                for key in ("given", "family")
            ).strip()
        if name:
            authors.append(name)
    lines = [
        "<!DOCTYPE html><html><head><meta charset=\"utf-8\"><title>",
        html.escape(title),
        "</title></head><body><article><h1>",
        html.escape(title),
        "</h1><p>DOI ",
        html.escape(found),
        "</p>",
    ]
    if authors:
        lines += ["<p>Authors: ", html.escape(", ".join(authors)), "</p>"]
    abstract = work.get("abstract") or ""
    if abstract:
        lines += ["<p>Abstract: ", html.escape(_strip(str(abstract))), "</p>"]
    container = work.get("container-title")
    if isinstance(container, list) and container:
        lines += ["<p>Journal: ", html.escape(_strip(str(container[0]))), "</p>"]
    lines += ["</article></body></html>"]
    return "".join(lines)


def fetch_text(url: str, *, timeout: float = 10.0) -> str | None:
    """Exact Crossref metadata for ``url``, or None. Never raises."""
    for doi in _candidates(url):
        target = _API.format(doi=urllib.parse.quote(doi, safe="/"))
        try:
            raw, status = _get(target, timeout)
        except (OSError, ValueError, urllib.error.URLError):
            continue
        if status != 200 or not raw or len(raw) > _MAX_BODY:
            continue
        try:
            data = json.loads(raw.decode("utf-8", "replace"))
        except ValueError:
            continue
        if not isinstance(data, dict):
            continue
        work = data.get("message")
        if not isinstance(work, dict):
            continue
        text = render(work, doi)
        if text:
            return text
    return None
