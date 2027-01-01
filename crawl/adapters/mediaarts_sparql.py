"""Exact Media Arts Database record recovery through its public SPARQL endpoint."""
from __future__ import annotations

import re
import urllib.error
import urllib.parse
import urllib.request

_HOST = "mediaarts-db.artmuseums.go.jp"
_ID = re.compile(r"^/id/([A-Z]\d+)/?$")
_MAX_BODY = 200_000
_SUBJECT = "https://mediaarts-db.artmuseums.go.jp/id/"


def parse_id(url: str) -> str | None:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if (parts.hostname or "").lower() != _HOST or parts.query or parts.fragment:
        return None
    match = _ID.fullmatch(parts.path)
    return match.group(1) if match else None


def render(body: bytes, record_id: str) -> str | None:
    fields = {
        "http://www.w3.org/2000/01/rdf-schema#label": "title",
        "http://purl.org/dc/terms/creator": "creator",
        "https://schema.org/datePublished": "published",
        "https://schema.org/publisher": "publisher",
        "https://schema.org/identifier": "identifier",
        "https://mediaarts-db.artmuseums.go.jp/data/property#originalWorkCreator": "original creator",
    }
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        return None
    # The endpoint ships Turtle with \uXXXX escapes; unicode_escape on the
    # decoded str would mangle any raw UTF-8 (Japanese titles), so unescape
    # only the escape sequences and leave real characters alone.
    decoded = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), text)
    subject = _SUBJECT + record_id
    values: dict[str, str] = {}
    for line in decoded.splitlines():
        match = re.match(
            r"^<([^>]+)>\s+<([^>]+)>\s+\"([^\"]*)\"(?:@[^\s]+)?\s*\.\s*$", line
        )
        if match is None or match.group(1) != subject:
            continue
        label = fields.get(match.group(2))
        if label and label not in values:
            values[label] = match.group(3)
    if values.get("identifier") != record_id or not values.get("title"):
        return None
    title = values["title"].replace("\u3000", " ")
    parts = [
        f"Media Arts Database record {record_id} is titled {title}.",
    ]
    if values.get("creator"):
        parts.append(f"The creator is {values['creator']}.")
    if values.get("original creator"):
        parts.append(f"The original work creator is {values['original creator']}.")
    if values.get("published"):
        parts.append(f"It was published on {values['published']}.")
    if values.get("publisher"):
        parts.append(f"The publisher is {values['publisher']}.")
    return " ".join(parts)


def fetch_text(url: str, *, timeout: float = 15.0) -> str | None:
    record_id = parse_id(url)
    if record_id is None:
        return None
    query = urllib.parse.quote(f"DESCRIBE <{_SUBJECT}{record_id}>", safe="")
    target = f"https://{_HOST}/sparql?query={query}&format=text/turtle"
    try:
        req = urllib.request.Request(
            target,
            headers={"User-Agent": "crawl/0.1 (exact Media Arts SPARQL route)", "Accept": "text/turtle"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as response:
            body = response.read(_MAX_BODY + 1)
            status = int(response.status)
    except (OSError, ValueError, urllib.error.URLError):
        return None
    if status != 200 or not body or len(body) > _MAX_BODY:
        return None
    return render(body, record_id)
