"""Exact gob.pe legal-page recovery through its official attached PDF."""
from __future__ import annotations

import html
import re
import urllib.error
import urllib.parse
import urllib.request

from crawl.adapters import pdf as pdf_api

_HOST = "www.gob.pe"
_CDN = "cdn.www.gob.pe"
_MAX_HTML = 2_000_000
_MAX_PDF = 25_000_000
_DOC_ID = re.compile(r"/normas-legales/(\d+)-[A-Za-z0-9_-]+/?$")


def parse_document(url: str) -> str | None:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if (parts.hostname or "").lower() != _HOST or parts.query or parts.fragment:
        return None
    match = _DOC_ID.search(parts.path)
    return match.group(1) if match else None


def find_pdf(html_body: bytes, document_id: str) -> str | None:
    raw = html_body[:_MAX_HTML].decode("utf-8", "replace")
    for candidate in re.findall(r'href=["\']([^"\']+\.PDF[^"\']*)["\']', raw, re.IGNORECASE):
        url = html.unescape(candidate)
        if document_id in url and (urllib.parse.urlsplit(url).hostname or "").lower() == _CDN:
            return url
    return None


def _get(url: str, timeout: float, limit: int) -> bytes:
    req = urllib.request.Request(
        url, headers={"User-Agent": "crawl/0.1 (exact gob.pe PDF route)"}
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read(limit + 1)
    if not body or len(body) > limit:
        raise ValueError("empty or oversized gob.pe response")
    return body


def fetch_text(url: str, *, timeout: float = 15.0) -> str | None:
    document_id = parse_document(url)
    if document_id is None:
        return None
    try:
        page = _get(url, min(timeout / 3, 6.0), _MAX_HTML)
        target = find_pdf(page, document_id)
        if target is None:
            return None
        data = _get(target, timeout, _MAX_PDF)
        text = pdf_api.extract_pdf(data, target).text
    except (OSError, ValueError, urllib.error.URLError, pdf_api.PdfError):
        return None
    return text.strip() or None
