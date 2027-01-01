"""Optica article recovery through Crossref URL identity."""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse

from crawl._internal import plain_http
from crawl.adapters import crossref

_HOST = "opg.optica.org"
_SEARCH = "https://api.crossref.org/works?query.bibliographic={uri}&rows=10"
_MAX_BODY = 2_000_000


def parse_uri(url: str) -> str | None:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if (parts.hostname or "").lower() != _HOST or not parts.path.endswith("/abstract.cfm"):
        return None
    query = urllib.parse.parse_qs(parts.query)
    uri = (query.get("URI") or query.get("uri") or [""])[0]
    return uri if re.fullmatch(r"oe-\d+-\d+-\d+", uri) else None


def parse_doi(url: str) -> str | None:
    """Exact DOI from an Optica abstract landing URL."""
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if (parts.hostname or "").lower() != _HOST or not parts.path.endswith("/abstract.cfm"):
        return None
    value = urllib.parse.parse_qs(parts.query).get("doi", [""])[0].strip()
    if not value:
        # Crossref DOIs contain an unescaped slash, so parse_qs treats the
        # suffix as a second query key. Take the raw value up to the next key.
        match_doi = re.search(r"(?:^|&)doi=([^&]+)", parts.query, re.I)
        if match_doi is not None:
            value = urllib.parse.unquote(match_doi.group(1)).strip()
    return value.lower() if re.fullmatch(r"10\.\d{4,9}/\S+", value, re.I) else None


_get = plain_http.getter("application/json", "crawl/0.1 (exact Optica route)", _MAX_BODY)


def _json(url: str, timeout: float) -> dict | None:
    try:
        raw, status = _get(url, timeout)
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
    message = data.get("message")
    return message if isinstance(message, dict) else None


def fetch_text(url: str, *, timeout: float = 10.0) -> str | None:
    doi = parse_doi(url)
    if doi is not None:
        data = _json("https://api.crossref.org/works/" + urllib.parse.quote(doi, safe="/"), timeout)
        if not isinstance(data, dict):
            return None
        if str(data.get("DOI") or "").lower() != doi:
            return None
        rendered = crossref.render(data, str(data.get("DOI") or ""))
        return rendered or None
    uri = parse_uri(url)
    if uri is None:
        return None
    search = _SEARCH.format(uri=urllib.parse.quote(uri))
    data = _json(search, timeout)
    if not isinstance(data, dict):
        return None
    items = data.get("items")
    if not isinstance(items, list):
        return None
    for item in items:
        if not isinstance(item, dict):
            continue
        resource = ((item.get("resource") or {}).get("primary") or {}).get("URL")
        if str(resource).rstrip("/") != url.rstrip("/"):
            continue
        parts = uri.split("-")
        if (
            str(item.get("volume") or "") != parts[1]
            or str(item.get("issue") or "") != parts[2]
            or str(item.get("page") or "") != parts[3]
        ):
            continue
        rendered = crossref.render(item, str(item.get("DOI") or ""))
        if rendered:
            return rendered
    return None
