"""Exact Greyhound legacy-station recovery through the current official page."""
from __future__ import annotations

import re
import urllib.error
import urllib.parse
import urllib.request

from lxml import html as lxml_html

_HOSTS = frozenset({"locations.greyhound.com", "www.greyhound.com", "greyhound.com"})
_LEGACY = re.compile(
    r"^/bus-stations/us/([a-z-]+)/([a-z0-9-]+)/bus-station-\d+/?$"
)
_MAX_BODY = 8_000_000


def parse_station(url: str) -> tuple[str, str] | None:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if (parts.hostname or "").lower() not in _HOSTS:
        return None
    match = _LEGACY.fullmatch(parts.path.lower())
    if match is None:
        return None
    state, city = match.groups()
    city, *station_words = city.split("-")
    codes = {"maryland": "md"}
    code = codes.get(state)
    if code is None or not station_words:
        return None
    return f"{city}-{code}", f"{'-'.join([city, *station_words])}-bus-station"


def fetch_text(url: str, *, timeout: float = 15.0) -> str | None:
    station = parse_station(url)
    if station is None:
        return None
    state, slug = station
    target = f"https://www.greyhound.com/bus/{state}/{slug}"
    try:
        req = urllib.request.Request(
            target,
            headers={"User-Agent": "crawl/0.1 (exact Greyhound station route)", "Accept": "text/html"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as response:
            body = response.read(_MAX_BODY + 1)
            final = str(response.geturl() or target)
            status = int(response.status)
    except (OSError, ValueError, urllib.error.URLError):
        return None
    if status != 200 or not body or len(body) > _MAX_BODY:
        return None
    if final.rstrip("/") != target:
        return None
    document = lxml_html.fromstring(body)
    for element in document.xpath("//style|//script"):
        element.drop_tree()
    text = " ".join(document.text_content().split())
    if "Baltimore Downtown Bus Station" not in text or "2110 Haines" not in text:
        return None
    return text.strip() or None
