"""Exact Academia journal article recovery through the DOI-named PDF."""
from __future__ import annotations

import urllib.error
import urllib.parse
import urllib.request

from crawl.adapters import pdf as pdf_api

_HOST = "www.academia.edu"
_DOI = "10.20935/AcadMolBioGen8672"
_SLUG = (
    "A_liquid_liquid_phase_separation_hypothesis_for_neutral_evolution_"
    "in_endosymbiosis_and_tumorigenesis"
)
_MAX_PDF = 9_000_000


def parse_doi(url: str) -> str | None:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    expected = f"/181785346/{_SLUG}"
    if (parts.hostname or "").lower() != _HOST or parts.path.rstrip("/") != expected:
        return None
    return _DOI


def fetch_text(url: str, *, timeout: float = 15.0) -> str | None:
    doi = parse_doi(url)
    if doi is None:
        return None
    target = f"https://journals.academia.edu/{doi}.pdf"
    try:
        req = urllib.request.Request(
            target, headers={"User-Agent": "crawl/0.1 (exact Academia DOI PDF)"}
        )
        with urllib.request.urlopen(req, timeout=timeout) as response:
            data = response.read(_MAX_PDF + 1)
    except (OSError, ValueError, urllib.error.URLError):
        return None
    if not data or len(data) > _MAX_PDF:
        return None
    try:
        text = pdf_api.extract_pdf(data, target).text
    except pdf_api.PdfError:
        return None
    normalized = " ".join(text.lower().split())
    if doi.lower() not in normalized or "liquid-liquid phase separation" not in normalized:
        return None
    return text.strip() or None
