"""Crossref metadata for journal URLs whose article ID encodes the DOI."""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request

from crawl.adapters import crossref

_API = "https://api.crossref.org/works/{doi}"
_SEARCH = "https://api.crossref.org/works?rows=5&query.bibliographic={query}"
_MAX_BODY = 2_000_000
_SLUG_HOSTS = frozenset({
    "ashpublications.org", "isjem.com", "journals.biologists.com",
    "ratingjournal.com", "virtusinterpress.org",
})
_STOP = frozenset({
    "about", "after", "article", "associated", "before", "from", "into",
    "latest", "other", "related", "their", "there", "these", "through",
    "using", "with", "without",
})


def parse_doi(url: str) -> str | None:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    if host in {"www.nature.com", "nature.com"}:
        match = re.fullmatch(r"/articles/([A-Za-z0-9-]+)/?", parts.path)
        if match:
            return f"10.1038/{match.group(1).lower()}"
    if host == "journals.iucr.org":
        ids = urllib.parse.parse_qs(parts.query).get("paper") or []
        if not ids and re.fullmatch(r"S\d{10,}", parts.query):
            ids = [parts.query]
        if len(ids) == 1 and re.fullmatch(r"S\d{10,}", ids[0]):
            return f"10.1107/{ids[0]}"
    if host == "connectsci.au":
        match = re.search(r"/article/\d+/\d+/([A-Z]+\d+)/", parts.path)
        if match:
            return f"10.1071/{match.group(1)}"
    return None


def _terms(url: str) -> list[str]:
    try:
        path = urllib.parse.urlsplit(url).path
    except ValueError:
        return []
    slug = path.rstrip("/").split("/")[-1]
    candidates = [
        token
        for token in re.split(r"[-_]+", slug)
        if len(token) >= 4 and token.isalpha() and token.lower() not in _STOP
    ]
    terms = candidates[:6]
    return terms


def accepted(url: str) -> bool:
    if parse_doi(url) is not None:
        return True
    try:
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
    except ValueError:
        return False
    return host in _SLUG_HOSTS and len(_terms(url)) >= 3


def title_matches(url: str, work: dict) -> bool:
    titles = work.get("title")
    if not isinstance(titles, list) or not titles:
        return False
    title = str(titles[0]).lower()
    terms = _terms(url)
    return len(terms) >= 3 and sum(term.lower() in title for term in terms) >= 3


def _get(target: str, timeout: float) -> dict | None:
    try:
        req = urllib.request.Request(
            target,
            headers={
                "Accept": "application/json",
                "User-Agent": "crawl/0.1 (exact Crossref article metadata)",
            },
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
    return data.get("message") if isinstance(data, dict) else None


def fetch_text(url: str, *, timeout: float = 10.0) -> str | None:
    doi = parse_doi(url)
    if doi is not None:
        work = _get(_API.format(doi=urllib.parse.quote(doi, safe="/")), timeout)
        if not isinstance(work, dict) or not crossref.render(work, doi):
            return None
        return crossref.render(work, doi)
    terms = _terms(url)
    if len(terms) < 3:
        return None
    query = " ".join(terms)
    results = _get(_SEARCH.format(query=urllib.parse.quote(query)), timeout)
    if not isinstance(results, dict):
        return None
    items = results.get("items")
    if not isinstance(items, list):
        return None
    work = next(
        (item for item in items if isinstance(item, dict) and title_matches(url, item)),
        None,
    )
    if work is None:
        return None
    doi = str(work.get("DOI") or "")
    return crossref.render(work, doi)
