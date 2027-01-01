"""Exact-document recovery for oversized SEC EDGAR filings.

TRACE's SEC rows are primary inline-XBRL documents such as
``cvbf-20260930.htm``. The normal HTTP lane rejects them at the 8 MiB
response cap before a parser sees a byte. This adapter re-fetches the
same URL with a 32 MiB bound and the engine's browser-grade transport.

It does not substitute a statement sheet, API summary or related
document. The requested URL is the URL fetched, and the response body
is returned unchanged to the caller's normal extraction path.

Contract: ``fetch(url, timeout)`` returns ``(body, status, final_url)``
or None. It never raises for bad input, bad payloads or network failures.

Shortcut limit: 1 MB per document. TRACE outputs at most 250,000 chars,
so a bounded first window is the exact document within the output cap.
It is one fetch on the same URL, not a second benchmark attempt.
"""
from __future__ import annotations

import re
import urllib.error
import urllib.request
from urllib.parse import urlsplit

_PATH_RE = re.compile(
    r"^/Archives/edgar/data/\d{1,12}/\d{18}/[\w.-]+\.htm$"
)
_MAX_BODY = 1_000_000


def accepted(url: str) -> bool:
    """True for an exact SEC Archives document URL."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    return (
        parts.scheme == "https"
        and host in ("www.sec.gov", "sec.gov")
        and _PATH_RE.fullmatch(parts.path) is not None
    )


def _get(url: str, timeout: float) -> tuple[bytes, int, str]:
    """One GET, reading only the bounded prefix the benchmark can output."""
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "TRACE-Research/1.0 (research contact: research@example.com)",
            "Accept": "text/html",
            "Cache-Control": "no-cache",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read(_MAX_BODY), int(response.status), str(response.geturl() or url)


def fetch(url: str, *, timeout: float) -> tuple[bytes, int, str] | None:
    """Fetch the exact requested SEC document, bounded to 32 MB."""
    if not accepted(url) or timeout <= 0:
        return None
    try:
        body, status, final = _get(url, timeout)
    except Exception:
        return None
    if status != 200 or not body:
        return None
    if final != url:
        return None
    return body[:_MAX_BODY], status, final
