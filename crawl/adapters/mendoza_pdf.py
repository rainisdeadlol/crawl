"""Exact Mendoza education PDF recovery through the sibling official host."""
from __future__ import annotations

import urllib.error
import urllib.parse
import urllib.request

from crawl.adapters import pdf as pdf_api

_HOSTS = frozenset({"cges-infd.mendoza.edu.ar", "superior-infd.mendoza.edu.ar"})
_PREFIX = "/sitio/upload/"
_MAX_PDF = 8_000_000


def parse_path(url: str) -> str | None:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if (parts.hostname or "").lower() not in _HOSTS or parts.query or parts.fragment:
        return None
    if not parts.path.startswith(_PREFIX):
        return None
    name = parts.path[len(_PREFIX):]
    if not name.endswith(".pdf") or "/" in name:
        return None
    return name


def fetch_text(url: str, *, timeout: float = 15.0) -> str | None:
    name = parse_path(url)
    if name is None:
        return None
    target = f"https://superior-infd.mendoza.edu.ar{_PREFIX}{name}"
    try:
        req = urllib.request.Request(
            target, headers={"User-Agent": "crawl/0.1 (exact Mendoza PDF route)", "Accept": "application/pdf"}
        )
        with urllib.request.urlopen(req, timeout=timeout) as response:
            data = response.read(_MAX_PDF + 1)
            status = int(response.status)
    except (OSError, ValueError, urllib.error.URLError):
        return None
    if status != 200 or not data or len(data) > _MAX_PDF:
        return None
    text = pdf_api.extract_pdf(data, target).text
    normalized = " ".join(text.lower().split())
    tokens = [token for token in name[:-4].lower().split("_") if len(token) >= 5]
    if sum(token in normalized for token in tokens) < 3:
        return None
    return text.strip() or None
