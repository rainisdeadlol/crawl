"""Deterministic local access judge v3, provider-blind and target-blind.

Implements the observable TRACE v6 page-access rubric from returned text only.
No URL, title, category, identity or provider is part of the verdict.
"""
from __future__ import annotations

import re

_CHROME = frozenset("""
accept all or manage cookies cookie consent required proceed sign in log login
email password forgot terms privacy help menu subscribe subscription navigation nav
home about contact loading browser unsupported enable javascript verify you are
human captcha security robot access denied post not found page trending popular
stories related recommendations sidebar news latest the a an and for from with
your into how what why when where this that is of on at by it we our not just
moment checking blocked unusual traffic attention continue to are you offset
""".split())
_MAIN_ERRORS = (
    "post not found", "page not found", "not found", "does not exist",
    "doesn't exist", "no longer available", "we couldn't find",
    "could not find", "error 404", "http 404",
)
_BARRIERS = (
    "verify you are human", "just a moment", "checking your browser",
    "access denied", "request blocked", "unusual traffic",
    "attention required", "captcha", "security check", "robot check",
    "enable javascript", "loading...", "unsupported", "sign in", "log in",
    "login", "password", "consent", "accept all", "mandatory login",
    "subscribe to continue", "subscription required", "members only",
)
_FILE_MARKERS = ("%pdf-", "jvberi", "ivborw0k", "data:image/", "data:font/")
_RECORD_TERMS = ("preview", "download", "purchase", "abstract", "author")


def excerpts(text: str) -> tuple[str, bool]:
    """Same 12k evidence budget as official TRACE v6."""
    raw = text or ""
    if len(raw) <= 12000:
        return raw, False
    middle = (len(raw) - 4000) // 2
    offsets = (0, middle, len(raw) - 4000)
    joined = "\n".join(f"[Offset {offset}]\n{raw[offset:offset + 4000]}" for offset in offsets)
    return joined, True


def _tokens(value: str) -> list[str]:
    return re.findall(r"[^\W\d_]+", value.lower(), re.UNICODE)


def _main_error(low: str) -> bool:
    return any(phrase in low for phrase in _MAIN_ERRORS) or re.search(r"\b404\b", low) is not None


def _barrier(low: str) -> bool:
    return any(phrase in low for phrase in _BARRIERS)


def _page_data(low: str) -> bool:
    if any(marker in low for marker in _FILE_MARKERS):
        return True
    if re.search(r"[a-z0-9+/=]{200,}", low):
        return True
    if "doi:" in low or "doi.org" in low:
        return True
    if re.search(r"[a-z][a-z'-]+\s*\(\d{4}\)", low):
        return True
    if re.search(r"\bvol(?:ume)?\b\s*\d+", low) and any(term in low for term in _RECORD_TERMS):
        return True
    skip_boundary = False
    for line in low.splitlines():
        if line.startswith("[offset "):
            skip_boundary = True
            continue
        words = _tokens(line)
        if skip_boundary and len(words) > 2:
            words = words[1:-1]
        skip_boundary = False
        if len(words) < 5:
            continue
        distinct = {word for word in words if word not in _CHROME}
        if len(distinct) >= 2:
            return True
    return False


def score(text: str) -> dict:
    raw = text or ""
    if not raw.strip():
        return {"verdict": "not_accessed", "reason": "empty", "sampled": False}
    evidence, sampled = excerpts(raw)
    low = evidence.lower()
    if _main_error(low):
        return {"verdict": "not_accessed", "reason": "main-page error", "sampled": sampled}
    data = _page_data(low)
    if _barrier(low) and not data:
        return {"verdict": "not_accessed", "reason": "barrier", "sampled": sampled}
    if data:
        return {"verdict": "accessed", "reason": "page data", "sampled": sampled}
    if sampled:
        return {"verdict": "unclear", "reason": "thin sampled chrome", "sampled": sampled}
    return {"verdict": "not_accessed", "reason": "empty shell", "sampled": sampled}
