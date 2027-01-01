"""Enhanced Voting public election API for exact result pages."""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse

from crawl._internal import plain_http

_HOST = "app.enhancedvoting.com"
_PREFIX = "/results/public/"
_MAX_BODY = 2_000_000


def parse_election(url: str) -> tuple[str, str] | None:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if (parts.hostname or "").lower() != _HOST or not parts.path.startswith(_PREFIX):
        return None
    match = re.match(
        r"^/results/public/([a-z0-9-]+)/elections/([A-Za-z0-9_]+)(?:/|$)", parts.path
    )
    if match is None:
        return None
    jurisdiction, election_id = match.groups()
    return jurisdiction, election_id


_get = plain_http.getter("application/json", "crawl/0.1 (public election API)", _MAX_BODY)


def _text(value: object) -> str:
    if isinstance(value, list):
        return " ".join(
            str(item.get("text") or "") for item in value if isinstance(item, dict)
        ).strip()
    return str(value or "").strip()


def render(record: dict, jurisdiction: str, election_id: str, url: str) -> str | None:
    name = _text(record.get("name"))
    date = str(record.get("electionDate") or "").strip()
    if not name or not date:
        return None
    lines = [
        (
            f"Election: {name}. Date: {date}. Jurisdiction: {jurisdiction}. "
            f"Election ID: {election_id}."
        ),
        f"Ballots cast: {record.get('ballotsCast', 0)}. "
        f"Total voters: {record.get('totalVoters', 0)}. "
        f"Official results: {str(record.get('isOfficialResults')).lower()}. "
        f"As of: {str(record.get('asOf') or '')}.",
    ]
    statuses = []
    for item in record.get("precinctReportingStatus") or []:
        if isinstance(item, dict):
            label = _text(item.get("groupName"))
            if label:
                statuses.append(f"{label}: {item.get('value', 0)}")
    if statuses:
        lines.append("Precinct reporting status. " + ". ".join(statuses) + ".")
    groups = [_text(item.get("groupName")) for item in record.get("countGroups") or []]
    groups = [group for group in groups if group]
    if groups:
        lines.append("Count groups: " + ", ".join(groups) + ".")
    parties = [_text(item.get("name")) for item in record.get("parties") or []]
    parties = [party for party in parties if party]
    if parties:
        lines.append("Parties on the ballot: " + ", ".join(parties) + ".")
    lines.append(f"Source page: {url}.")
    return " ".join(lines)


def fetch_text(url: str, *, timeout: float = 10.0) -> str | None:
    parsed = parse_election(url)
    if parsed is None:
        return None
    jurisdiction, election_id = parsed
    target = (
        "https://app.enhancedvoting.com/results/public/api/elections/"
        f"{jurisdiction}/{election_id}"
    )
    try:
        raw, status = _get(target, timeout)
    except (OSError, ValueError, urllib.error.URLError):
        return None
    if status != 200 or not raw or len(raw) > _MAX_BODY:
        return None
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    return render(data, jurisdiction, election_id, url)
