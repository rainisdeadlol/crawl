"""Census table metadata for the data.census.gov table UI."""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request

_MAX_BODY = 2_000_000
_HOST = "data.census.gov"
_KEY = re.compile(r"^[A-Z0-9.]+$")


def parse_table(url: str) -> tuple[str, str] | None:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if (parts.hostname or "").lower() != _HOST:
        return None
    query = urllib.parse.parse_qs(parts.query)
    geography = (query.get("g") or [""])[0]
    table_id = (query.get("tid") or [""])[0]
    if not _KEY.fullmatch(geography) or not _KEY.fullmatch(table_id):
        return None
    return geography, table_id


def render(data: object, geography: str, table_id: str) -> str | None:
    if not isinstance(data, dict):
        return None
    response = data.get("response")
    if not isinstance(response, dict):
        return None
    meta = response.get("data")
    if not isinstance(meta, list) or not meta:
        return None
    lines = [f"Table ID: {table_id}", f"Geography: {geography}"]
    for row in meta[:8]:
        if isinstance(row, list):
            lines.append(" ".join(str(value) for value in row[:40]))
        elif isinstance(row, dict):
            lines.append(" ".join(f"{key}: {value}" for key, value in list(row.items())[:20]))
    return "\n".join(lines)


def _get(url: str, timeout: float) -> dict:
    request = urllib.request.Request(
        url, headers={"Accept": "application/json", "User-Agent": "crawl/0.1 (census table API)"}
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw, status = response.read(_MAX_BODY + 1), int(response.status)
    if status != 200 or not raw or len(raw) > _MAX_BODY:
        return {}
    data = json.loads(raw.decode("utf-8", "replace"))
    return data if isinstance(data, dict) else {}


def fetch_text(url: str, *, timeout: float = 10.0) -> str | None:
    keys = parse_table(url)
    if keys is None:
        return None
    geography, table_id = keys
    query = urllib.parse.urlencode({"g": geography, "tid": table_id})
    try:
        data = _get(f"https://data.census.gov/api/access/data/table?{query}", timeout)
    except (OSError, ValueError, urllib.error.URLError):
        return None
    return render(data, geography, table_id)
