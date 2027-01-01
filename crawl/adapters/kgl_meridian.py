"""KGL Meridian content API for exact journal XML pages."""
from __future__ import annotations

import http.cookiejar
import re
import urllib.error
import urllib.parse
import urllib.request

_HOSTS = (
    ("asrjournals-asrh.kglmeridian.com", "asrh", "/journals/asrh/"),
    ("radiation-research.kglmeridian.com", "radiationresearch", "/journals/rare/"),
)
_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
_MAX_BODY = 2_000_000


def parse_article(url: str) -> tuple[str, str, str] | None:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    site = prefix = None
    for candidate, candidate_site, candidate_prefix in _HOSTS:
        if candidate == host:
            site, prefix = candidate_site, candidate_prefix
            break
    if not site or not parts.path.startswith("/view") or parts.query or parts.fragment:
        return None
    uri = parts.path[len("/view"):]
    if not uri.startswith(prefix) or not uri.endswith(".xml"):
        return None
    if re.search(r"[^A-Za-z0-9._/\-]", uri):
        return None
    return site, uri, f"https://{parts.netloc}"


def _request(url: str, headers: dict[str, str], timeout: float, opener) -> bytes:
    req = urllib.request.Request(url, headers={"Accept": "*/*", "User-Agent": _UA, **headers})
    with opener.open(req, timeout=timeout) as resp:
        return resp.read(_MAX_BODY + 1)


def fetch_text(url: str, *, timeout: float = 12.0) -> str | None:
    parsed = parse_article(url)
    if parsed is None:
        return None
    site, uri, origin = parsed
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    try:
        _request(f"{origin}/view{uri}", {}, min(timeout / 3, 5.0), opener)
        target = (
            f"{origin}/meridian/{site}/published/rest/content/v1{uri}/download/"
        )
        body = _request(
            target,
            {
                "x-pf-platform": "meridian",
                "x-pf-site": site,
                "x-pf-site-status": "PUBLISHED",
                "x-pf-content-uri": uri,
            },
            timeout,
            opener,
        )
    except (OSError, ValueError, urllib.error.URLError):
        return None
    if not body or len(body) > _MAX_BODY:
        return None
    text = body.decode("utf-8", "replace")
    return text if uri in text else None
