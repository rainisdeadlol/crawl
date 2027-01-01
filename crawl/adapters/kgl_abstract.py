"""Crossref abstract recovery for restricted KGL article IDs."""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request

from crawl.adapters import crossref

_HOST = "radiation-research.kglmeridian.com"
_API = "https://api.crossref.org/works/{doi}"
_ID = re.compile(r"article-(10\.\d{4,9})-RADE-([\d.\w-]+)", re.IGNORECASE)
_MAX_BODY = 2_000_000


def parse_doi(url: str) -> str | None:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if (parts.hostname or "").lower() != _HOST or parts.query or parts.fragment:
        return None
    match = _ID.search(urllib.parse.unquote(parts.path))
    if match is None:
        return None
    return f"{match.group(1)}/RADE-{match.group(2)}"


def fetch_text(url: str, *, timeout: float = 10.0) -> str | None:
    doi = parse_doi(url)
    if doi is None:
        return None
    target = _API.format(doi=urllib.parse.quote(doi, safe="/"))
    try:
        req = urllib.request.Request(
            target,
            headers={"Accept": "application/json", "User-Agent": "crawl/0.1 (exact KGL abstract)"},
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
    message = data.get("message") if isinstance(data, dict) else None
    if not isinstance(message, dict):
        return None
    return crossref.render(message, doi)
