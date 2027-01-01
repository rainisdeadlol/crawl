"""ScienceDirect article identity through Elsevier's keyless coredata API."""
from __future__ import annotations

import html
import re
import urllib.error
import urllib.parse
import urllib.request

_MAX_BODY = 200_000
_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"
_TAG = re.compile(r"<[^>]+>")


def parse_pii(url: str) -> str | None:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if (parts.hostname or "").lower() not in ("www.sciencedirect.com", "sciencedirect.com"):
        return None
    match = re.fullmatch(r"/science/article/pii/([A-Z0-9]{10,30})/?", parts.path)
    return match.group(1) if match else None


def _field(raw: str, tag: str) -> str:
    match = re.search(r"<(?:\w+:)?"
                      + tag
                      + r"[^>]*>(.*?)</(?:\w+:)?"
                      + tag
                      + r">", raw, re.DOTALL)
    if match is None:
        return ""
    return html.unescape(_TAG.sub(" ", match.group(1))).strip()


def render(body: bytes, pii: str) -> str | None:
    raw = body.decode("utf-8", "replace")
    if pii not in raw:
        return None
    title = _field(raw, "title")
    doi = _field(raw, "identifier")
    journal = _field(raw, "publicationName")
    date = _field(raw, "coverDate")
    if not title:
        return None
    lines = [f"PII: {pii}", f"Title: {title}"]
    if doi:
        lines.append(f"DOI: {doi}")
    if journal:
        lines.append(f"Journal: {journal}")
    if date:
        lines.append(f"Cover date: {date}")
    lines.append("Source: Elsevier article coredata API")
    return "\n".join(lines)


def fetch_text(url: str, *, timeout: float = 10.0) -> str | None:
    pii = parse_pii(url)
    if pii is None:
        return None
    target = (
        "https://api.elsevier.com/content/article/pii/"
        + urllib.parse.quote(pii)
        + "?httpAccept=text/xml"
    )
    try:
        req = urllib.request.Request(target, headers={"User-Agent": _UA, "Accept": "text/xml"})
        with urllib.request.urlopen(req, timeout=timeout) as response:
            raw, status = response.read(_MAX_BODY + 1), int(response.status)
    except (OSError, ValueError, urllib.error.URLError):
        return None
    if status != 200 or not raw or len(raw) > _MAX_BODY:
        return None
    return render(raw, pii)
