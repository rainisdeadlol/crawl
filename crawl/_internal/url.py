"""URL canonicalization used by discovery to dedupe frontier entries.

Steals the RFC 3986 normalization rules (the urlcanon pattern): lowercase scheme
and host, drop the fragment, default port and credentials, remove dot-segments,
and normalize percent-encoding (decode unreserved, uppercase the hex). Two URLs
that differ only by these equivalent spellings dedupe to one.
"""

import re
from collections.abc import Iterable
from types import MappingProxyType
from urllib.parse import urlsplit, urlunsplit

_DEFAULT_PORTS = MappingProxyType({"http": 80, "https": 443})
_UNRESERVED = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~"
)


def _normalize_percent_encoding(value: str) -> str:
    out = []
    i = 0
    while i < len(value):
        char = value[i]
        if char == "%" and i + 3 <= len(value):
            hex_digits = value[i + 1 : i + 3]
            try:
                decoded = chr(int(hex_digits, 16))
            except ValueError:
                out.append(char)
                i += 1
                continue
            if decoded in _UNRESERVED:
                out.append(decoded)
            else:
                out.append("%" + hex_digits.upper())
            i += 3
        else:
            out.append(char)
            i += 1
    return "".join(out)


def _remove_dot_segments(path: str) -> str:
    # RFC 3986 section 5.2.4.
    out: list[str] = []
    while path:
        if path.startswith("../"):
            path = path[3:]
        elif path.startswith("./"):
            path = path[2:]
        elif path.startswith("/./"):
            path = "/" + path[3:]
        elif path == "/.":
            path = "/"
        elif path.startswith("/../"):
            path = "/" + path[4:]
            if out:
                out.pop()
        elif path == "/..":
            path = "/"
            if out:
                out.pop()
        elif path in (".", ".."):
            path = ""
        else:
            start = 1 if path.startswith("/") else 0
            end = path.find("/", start)
            if end == -1:
                end = len(path)
            out.append(path[:end])
            path = path[end:]
    return "".join(out)


def _strip_tracking_params(query: str) -> str:
    """Drop analytics tags so one page is not N dedupe keys (trawl's policy).

    Segment-level: surviving params keep their raw encoding byte-for-byte.
    """
    if not query:
        return query
    kept = [
        part
        for part in query.split("&")
        if part and not _TRACKING_PARAM.match(part.split("=", 1)[0])
    ]
    return "&".join(kept)


_TRACKING_PARAM = re.compile(
    r"^(?:utm_[^=]*|mc_[^=]*|fbclid|gclid|dclid|msclkid|twclid|_ga|_gac[^=]*)$",
    re.I,
)


def normalize(url: str) -> str:
    """Canonical http(s) URL, or "" when the input cannot name one."""
    if not isinstance(url, str):
        return ""
    try:
        parts = urlsplit(url.strip())
        scheme = parts.scheme.lower()
        if scheme not in _DEFAULT_PORTS or not parts.hostname:
            return ""
        port = parts.port
    except ValueError:
        return ""
    host = parts.hostname.lower()
    if ":" in host:  # IPv6 literal needs brackets in the authority
        host = f"[{host}]"
    netloc = host if port in (None, _DEFAULT_PORTS[scheme]) else f"{host}:{port}"
    path = _remove_dot_segments(parts.path or "/")
    path = _normalize_percent_encoding(path)
    query = _normalize_percent_encoding(_strip_tracking_params(parts.query))
    return urlunsplit((scheme, netloc, path, query, ""))


def dedupe(urls: Iterable[str], limit: int | None = None) -> list[str]:
    """Normalized URLs with the first occurrence of each kept, in order."""
    seen: set[str] = set()
    out: list[str] = []
    for raw in urls:
        if limit is not None and len(out) >= limit:
            break
        url = normalize(raw)
        if not url or url in seen:
            continue
        seen.add(url)
        out.append(url)
    return out
