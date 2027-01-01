"""Federal Register document text without touching federalregister.gov.

The FR origin blocks this egress and its own full-text URLs redirect to
``unblock.federalregister.gov``. GPO's govinfo publishes every FR granule at a
stable key-free URL built from the document path, so one request recovers the
document: official source, no key, no proxy, no CAPTCHA solver.

Return contract: document HTML as ``str``, or ``None`` when the URL is not an
FR document or the fetched body is not trustworthy.

Shortcut limits (upgrade when one bites):
- govinfo FR pages must carry ``[FR Doc No:``; GPO's FR framing has for years.
  A future markup change that drops it makes every row return None.
- 512 KB cap and 200-char floor; larger or thinner granules return None
  rather than being truncated or shipped as a win.
- Only ``www.federalregister.gov`` and ``federalregister.gov`` document paths
  are accepted; other FR pages (dockets, search) are left to the live lane.
"""
from __future__ import annotations

import datetime
import re
import urllib.error
import urllib.request
from urllib.parse import urlsplit

_FR_HOSTS = frozenset({"federalregister.gov", "www.federalregister.gov"})
_DOC_PATH_RE = re.compile(
    r"/documents/(\d{4})/(\d{2})/(\d{2})/(\d{4}-\d{5})(?:/|$)"
)
_GOVINFO_TMPL = (
    "https://www.govinfo.gov/content/pkg/FR-{y}-{m}-{d}/html/{doc}.htm"
)
_MAX_BYTES = 512_000
_MIN_CHARS = 200
# Walls announce at the top; scan a bounded head, never a full article.
_HEAD_CHARS = 800
_WALL_MARKERS = (
    "unblock.federalregister.gov",
    "request access",
    "request has been flagged as potentially automated",
)
_FR_HEADER = "fr doc no:"


def parse_document(url: str) -> tuple[str, str, str, str] | None:
    """``(year, month, day, document_number)`` from a FR document path."""
    try:
        path = urlsplit(url).path
    except ValueError:
        return None
    match = _DOC_PATH_RE.search(path)
    if match is None:
        return None
    return match.group(1), match.group(2), match.group(3), match.group(4)


def govinfo_url(url: str) -> str | None:
    """Stable GPO govinfo HTML URL for a FR document, else None."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if (parts.hostname or "").lower() not in _FR_HOSTS:
        return None
    parsed = parse_document(url)
    if parsed is None:
        return None
    year, month, day, doc = parsed
    try:
        datetime.date(int(year), int(month), int(day))
    except ValueError:
        return None
    return _GOVINFO_TMPL.format(y=year, m=month, d=day, doc=doc)


def recover(url: str, *, timeout: float = 15.0) -> str | None:
    """Fetch the FR document from govinfo; text on success, None otherwise."""
    target = govinfo_url(url)
    if target is None:
        return None
    request = urllib.request.Request(
        target,
        headers={"User-Agent": "crawl/0.1", "Accept": "text/html"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = int(getattr(response, "status", 200))
            final = str(getattr(response, "url", "") or target)
            raw = response.read(_MAX_BYTES + 1)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None
    if status >= 400 or not raw or len(raw) > _MAX_BYTES:
        return None
    # Redirects are followed silently; the destination must stay on govinfo.
    if not (urlsplit(final).hostname or "").lower().endswith("govinfo.gov"):
        return None
    if raw.startswith(b"%PDF"):
        return None
    text = raw.decode("utf-8", "replace")
    if any(marker in text[:_HEAD_CHARS].lower() for marker in _WALL_MARKERS):
        return None
    if len(text) < _MIN_CHARS:
        return None
    # Structural check: an HTML 200 without FR framing is a placeholder.
    if _FR_HEADER not in text.lower():
        return None
    return text
