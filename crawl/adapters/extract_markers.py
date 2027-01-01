"""Degradation markers: why a 200 page's shipped text may not be the page.

Split out of extract.py (the 62KB module debt): these are self-contained
pure-text classifiers, used by TrafilaturaExtractPort and re-exported from
crawl.adapters.extract so every existing import keeps working.
"""
from __future__ import annotations

from collections import Counter

_PARKED_MARKERS = (
    "domain is for sale", "domain may be for sale", "buy this domain",
    "this domain is parked", "parked domain", "make an offer on this domain",
    "inquire about this domain", "domain has expired",
)
_SOFT404_MARKERS = (
    "page not found", "404 not found", "page you requested",
    "page does not exist", "page no longer available", "nothing found at this address",
)
# An h1 that IS one of these strings declares the URL dead, whatever the
# chrome around it. Exact-match only: a real article's h1 never equals it.
_H1_SOFT404 = frozenset((
    "page not found", "404", "404 error", "error 404", "not found",
    "page not found (404)",
))


def _dead_site_marker(text: str, title: str = "", h1: str = "") -> str | None:
    """A 200 page's own words saying it is dead or parked, or None.

    The short-text gate keeps real articles that merely mention the phrases
    (a story about a domain sale) from being flagged: the markers only count
    when the page is a stub, which is what parked and error pages are.
    Exception: an h1 that IS the error message ("Page not found") is the
    page declaring itself a 404 no matter how much help-centre chrome wraps
    it, so rich soft-404s are caught too.
    """
    h1n = " ".join((h1 or "").split()).lower()
    if h1n in _H1_SOFT404:
        return f"soft-404: <h1> {h1n!r} on a {len(text.strip())}-char page"
    low = f" {text.lower()} "
    head = f" {title.lower()} "
    if len(text.strip()) > 900:
        return None
    for marker in _PARKED_MARKERS:
        if marker in low or marker in head:
            return f"parked-domain: {marker!r} on a {len(text.strip())}-char page"
    for marker in _SOFT404_MARKERS:
        if marker in low or marker in head:
            return f"soft-404: {marker!r} on a {len(text.strip())}-char page"
    return None


def _degraded_reason(text: str) -> str | None:
    """Why a 200 page's shipped text is likely not the page, or None.

    Three measured classes beyond the parked/soft-404 markers:
    - the bot-wall shell: a wall's JS bundle text ships as content (a blind
      review hit airbnb.com: 2k chars of JS tokens, status ok);
    - the boilerplate loop: the same line repeated (imdb.com degraded to 880
      chars of one repeated string);
    - the script soup: the text dominated by code punctuation.
    """
    stripped = text.strip()
    if len(stripped) < 40:
        return None
    lines = [ln.strip() for ln in stripped.split("\n") if ln.strip()]
    if len(lines) >= 6:
        top = Counter(lines).most_common(1)[0]
        if top[1] >= 4 and top[1] / len(lines) > 0.5:
            return f"boilerplate-loop: one line repeated {top[1]}x of {len(lines)}"
    code_chars = sum(stripped.count(ch) for ch in "{}();=<>[]")
    if code_chars / max(1, len(stripped)) > 0.12:
        return "script-soup: the text is dominated by code punctuation (a bot wall?)"
    return None
