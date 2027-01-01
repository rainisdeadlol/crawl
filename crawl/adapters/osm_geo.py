"""OpenStreetMap place data for map URLs.

Google Maps and other proprietary map pages are JS apps whose terms forbid
scraping; OSM is the open dataset behind honest map crawling. One Nominatim
request resolves a place name or coordinates to places (name, address,
category, coordinates). No key, no proxy, no solver.

Return contract: plain-text place summary as ``str``, or ``None`` when the URL
is not a map request or nothing was found.

Shortcut limits (upgrade when one bites):
- Nominatim asks for at most one request per second and a real User-Agent;
  we send one and make one request per URL.
- A Google Maps URL is read ONLY for the place name or coordinates it
  contains; the Google page itself is never fetched.
- Short links (maps.app.goo.gl) need a redirect resolution first and are
  left to the live lane.
"""
from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request

_OSM_HOSTS = frozenset({"www.openstreetmap.org", "openstreetmap.org"})
_GMAPS_HOSTS = frozenset({"www.google.com", "google.com", "maps.google.com"})
_NOMINATIM = "https://nominatim.openstreetmap.org/"
_UA = "crawl/0.1 (+https://github.com/rainisdeadlol/crawl)"
_MAX_ITEMS = 3
_COORD_RE = re.compile(r"^-?\d{1,3}\.\d+,-?\d{1,3}\.\d+$")
_MAP_FRAGMENT = re.compile(r"map=\d+(?:\.\d+)?/(-?\d+\.\d+)/(-?\d+\.\d+)")
_AT_COORD = re.compile(r"@(-?\d+\.\d+),(-?\d+\.\d+)")
_PLACE_PATH = re.compile(r"/maps/place/([^/@]+)")


def parse_request(url: str) -> str | None:
    """A Nominatim query for a map URL, or None when the URL is not a map."""
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    if host in _OSM_HOSTS:
        query = urllib.parse.parse_qs(parts.query).get("query", [""])[0].strip()
        if query:
            return query
        m = _MAP_FRAGMENT.search(parts.fragment or "")
        if m:
            return f"{m.group(1)},{m.group(2)}"
        path = parts.path.strip("/")
        if path:
            return urllib.parse.unquote(path.replace("_", " "))
        return None
    if host in _GMAPS_HOSTS and "/maps" in parts.path:
        m = _PLACE_PATH.search(parts.path)
        if m:
            return urllib.parse.unquote_plus(m.group(1)).strip()
        m = _AT_COORD.search(parts.path)
        if m:
            return f"{m.group(1)},{m.group(2)}"
    return None


def _lookup(query: str, timeout: float) -> list[dict]:
    headers = {"User-Agent": _UA, "Accept": "application/json"}
    if _COORD_RE.match(query):
        lat, lon = query.split(",")
        url = (f"{_NOMINATIM}reverse?lat={lat}&lon={lon}&format=json"
               "&addressdetails=1&zoom=18")
    else:
        url = (f"{_NOMINATIM}search?q={urllib.parse.quote(query)}&format=json"
               f"&addressdetails=1&limit={_MAX_ITEMS}")
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - fixed host
        data = json.loads(resp.read().decode("utf-8", "replace"))
    if isinstance(data, dict):
        data = [data] if data.get("display_name") else []
    return data if isinstance(data, list) else []


def _render(items: list[dict]) -> str:
    lines = []
    for item in items[:_MAX_ITEMS]:
        name = str(item.get("name") or item.get("display_name") or "").split(",")[0].strip()
        address = str(item.get("display_name") or "").strip()
        kind = str(item.get("type") or item.get("class") or "").strip()
        lat, lon = item.get("lat"), item.get("lon")
        header = name or address or (f"{lat},{lon}" if lat and lon else "")
        if not header:
            continue
        lines.append(header)
        if address and address != header:
            lines.append(f"  {kind + ' | ' if kind else ''}{address}")
        if lat and lon:
            lines.append(f"  {lat}, {lon}")
        lines.append("")
    return "\n".join(lines).strip()


def fetch_text(url: str, timeout: float = 10.0) -> str | None:
    """Place summary for a map URL, or None (not a map, or nothing found)."""
    query = parse_request(url)
    if not query:
        return None
    try:
        items = _lookup(query, timeout)
    except Exception:  # noqa: BLE001 - a network miss is a miss
        return None
    text = _render(items)
    return text or None
