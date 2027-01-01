"""World Bank indicator API route for Cloudflare-challenged HTML pages."""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request

_HOST = "www.gbif.org"
_LOCATION_PAIRS = (("US", "US"), ("1W", "WLD"))
_MAX_BODY = 500_000
_UA = "crawl/0.1 (exact World Bank indicator route)"


def parse_request(url: str) -> tuple[str, tuple[str, ...]] | None:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if (parts.hostname or "").lower() != "data.worldbank.org":
        return None
    match = __import__("re").fullmatch(r"/indicator/([A-Z0-9.]+)/?", parts.path)
    if match is None:
        return None
    query = urllib.parse.parse_qs(parts.query)
    raw = (query.get("locations") or [""])[0]
    locations_map = dict(_LOCATION_PAIRS)
    codes = tuple(locations_map.get(part.upper(), "") for part in raw.split("-") if part)
    if not codes or any(not code for code in codes):
        return None
    return match.group(1), codes


def render(data: object, indicator: str, locations: tuple[str, ...]) -> str | None:
    if not isinstance(data, list) or len(data) != 2 or not isinstance(data[1], list):
        return None
    meta, rows = data
    if not isinstance(meta, dict) or meta.get("total") != len(rows):
        return None
    if not rows or any(not isinstance(row, dict) for row in rows):
        return None
    for row in rows:
        if ((row.get("indicator") or {}).get("id") or "") != indicator:
            return None
    found = tuple(str((row.get("country") or {}).get("id") or "") for row in rows)
    if set(found) != set(locations) or len(found) != len(locations):
        return None
    name = str((rows[0].get("indicator") or {}).get("value") or indicator)
    lines = [f"{indicator}: {name}"]
    for row in rows:
        country = str((row.get("country") or {}).get("value") or row.get("countryiso3code") or "")
        lines.append(f"{country} {row.get('date')}: {row.get('value')}")
    return "\n".join(lines)


def fetch_text(url: str, *, timeout: float = 10.0) -> str | None:
    parsed = parse_request(url)
    if parsed is None:
        return None
    indicator, locations = parsed
    target = (
        "https://api.worldbank.org/v2/country/"
        + ";".join(locations)
        + f"/indicator/{indicator}?format=json&per_page=100&mrnev=1"
    )
    try:
        req = urllib.request.Request(target, headers={"User-Agent": _UA, "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as response:
            raw, status = response.read(_MAX_BODY + 1), int(response.status)
    except (OSError, ValueError, urllib.error.URLError):
        return None
    if status != 200 or not raw or len(raw) > _MAX_BODY:
        return None
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return None
    return render(data, indicator, locations)
