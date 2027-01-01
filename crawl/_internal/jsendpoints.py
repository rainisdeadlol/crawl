"""Endpoint URLs mined from a page's inline JavaScript (the jsluice idea).

jsluice's lesson: context beats content. A URL that appears inside a call
like ``fetch(...)`` or ``location.assign(...)`` is far more likely to be a
real endpoint than a bare string literal, so matchers run precision-first
and bare literals are left to the prose miner entirely. Everything is
resolved against the page URL and capped; nothing is fetched here. The
frontier applies its own same-origin and robots gates to the output.
"""
from __future__ import annotations

import re
from urllib.parse import urljoin, urlsplit

_SCRIPT_RE = re.compile(r"<script\b[^>]*>(.*?)</script>", re.S | re.I)
_MAX_SCRIPT = 512 * 1024
_MAX_MINE_BYTES = 1_546_287  # same budget as datamine; a multi-MB page pays ~70 ms

# Precision-first matcher registry: (regex, capture group). A URL is only
# accepted from an anchor that states its intent (a call, a navigation, an
# assignment), never from a bare literal.
_MATCHERS = (
    (re.compile(r"""\bfetch\s*\(\s*(['"])([^'"]+)\1"""), 2),
    (re.compile(r"""\baxios\s*\.\s*(?:get|post|put|patch|delete|request)\s*\(\s*(['"])([^'"]+)\1"""), 2),
    (re.compile(r"""\$\.(?:ajax|get|post|getJSON)\s*\(\s*\{[^}]*?url\s*:\s*(['"])([^'"]+)\1"""), 2),
    (re.compile(r"""\.\s*open\s*\(\s*(['"])(?:GET|POST|PUT|DELETE|PATCH)\1\s*,\s*(['"])([^'"]+)\2"""), 3),
    (re.compile(r"""\blocation\s*\.\s*(?:assign|replace)\s*\(\s*(['"])([^'"]+)\1"""), 2),
    (re.compile(r"""\blocation\s*\.\s*(?:href|src)\s*=\s*(['"])([^'"]+)\1"""), 2),
    (re.compile(r"""\.\s*(?:src|href|action)\s*=\s*(['"])([^'"]+)\1"""), 2),
)

_SKIP_PREFIXES = ("#", "javascript:", "data:", "mailto:", "tel:", "about:")


def endpoint_urls(html: str, base_url: str, limit: int = 20) -> list[str]:
    """Endpoint URLs declared by the page's inline scripts, page-resolved.

    Relative URLs resolve against ``base_url``. Returns [] for a page with
    no scripts or no context-anchored endpoints."""
    if not html or not base_url:
        return []
    html = html[:_MAX_MINE_BYTES]
    origin = urlsplit(base_url)
    if origin.scheme not in {"http", "https"}:
        return []
    out: list[str] = []
    for match in _SCRIPT_RE.finditer(html):
        body = match.group(1)[:_MAX_SCRIPT]
        for pattern, group in _MATCHERS:
            for hit in pattern.finditer(body):
                candidate = hit.group(group).strip()
                if not candidate or candidate.startswith(_SKIP_PREFIXES):
                    continue
                if "{" in candidate or "${" in candidate:
                    continue  # a template literal or interpolation: unfillable
                resolved = urljoin(base_url, candidate)
                parts = urlsplit(resolved)
                if parts.scheme not in {"http", "https"} or not parts.hostname:
                    continue
                if resolved not in out:
                    out.append(resolved)
                if len(out) >= limit:
                    return out
    return out
