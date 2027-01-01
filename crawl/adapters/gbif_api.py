"""GBIF taxon-code route for Cloudflare-challenged HTML pages."""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request

_MAX_BODY = 200_000
_UA = "crawl/0.1 (exact GBIF taxon route)"


def parse_code(url: str) -> str | None:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if (parts.hostname or "").lower() != "www.gbif.org":
        return None
    match = re.fullmatch(r"/taxon/([2-9A-HJ-NP-Z]{4,8})/?", parts.path)
    return match.group(1) if match else None


def render(data: object, code: str) -> str | None:
    usage = data.get("usage") if isinstance(data, dict) else None
    if not isinstance(usage, dict) or usage.get("key") != code:
        return None
    name = str(usage.get("name") or "").strip()
    if not name:
        return None
    fields = (
        ("canonical name", usage.get("canonicalName")),
        ("authorship", usage.get("authorship")),
        ("rank", usage.get("rank")),
        ("status", usage.get("status")),
        ("code", usage.get("code")),
        ("genus", usage.get("genericName")),
        ("specific epithet", usage.get("specificEpithet")),
    )
    lines = [f"{code}: {name}"]
    lines += [f"{label}: {value}" for label, value in fields if value]
    classification = data.get("classification")
    if isinstance(classification, list):
        ranks = [
            str(entry.get("name") or "")
            for entry in classification
            if isinstance(entry, dict) and entry.get("name")
        ]
        if ranks:
            lines.append("Classification: " + ", ".join(ranks))
    diagnostics = data.get("diagnostics")
    if not isinstance(diagnostics, dict):
        diagnostics = {}
    matched = diagnostics.get("matchedID")
    if isinstance(matched, dict):
        title = str(matched.get("datasetTitle") or "")
        if title:
            lines.append("Source dataset: " + title)
    return "\n".join(lines)


def fetch_text(url: str, *, timeout: float = 10.0) -> str | None:
    code = parse_code(url)
    if code is None:
        return None
    target = (
        "https://api.gbif.org/v2/species/match?checklistKey=xcol&taxonID=col:"
        + urllib.parse.quote(code)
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
    return render(data, code)
