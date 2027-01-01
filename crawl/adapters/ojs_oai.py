"""OJS OAI-PMH metadata for exact article URLs behind publisher walls."""
from __future__ import annotations

import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

_MAX_BODY = 2_000_000
_UA = "crawl/0.1 (exact OJS OAI lookup)"
_HOSTS = frozenset({"cjos.histr.edu.ly", "journal.fi"})
_BASE = "/index.php/{journal}/en/oai"


def _identifier(host: str, article_id: str) -> str:
    if host == "journal.fi":
        return f"oai:journal.fi:article/{article_id}"
    return f"oai:ojs2.{host}:article/{article_id}"


def _endpoint(host: str, journal: str) -> str:
    if host == "journal.fi":
        return f"https://journal.fi/{journal}/oai"
    return f"https://{host}{_BASE.format(journal=journal)}"


def parse_article(url: str) -> tuple[str, str, str] | None:
    try:
        parts = urllib.parse.urlsplit(url)
        host = (parts.hostname or "").lower()
    except ValueError:
        return None
    if host not in _HOSTS:
        return None
    marker = "/article/view/"
    index = parts.path.find(marker)
    if index < 0:
        return None
    article_id = parts.path[index + len(marker) :].strip("/")
    if not article_id.isdigit():
        return None
    journal = parts.path[:index].rstrip("/").split("/")[-1]
    if not journal:
        return None
    return host, journal, article_id


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _texts(node: ET.Element, name: str) -> list[str]:
    return [
        " ".join(child.itertext()).strip()
        for child in node.iter()
        if _local(child.tag) == name and " ".join(child.itertext()).strip()
    ]


def render(xml: str, target: str) -> str | None:
    head = xml[:4096].lower()
    if "<!doctype" in head or "<!entity" in head:
        return None
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return None
    scoped = parse_article(target)
    if scoped is None:
        return None
    host, journal, article_id = scoped
    expected = _identifier(host, article_id)
    identifiers = _texts(root, "identifier")
    if expected not in identifiers:
        return None
    titles = _texts(root, "title")
    if not titles:
        return None
    lines = [
        f"Title: {titles[0]}",
        f"Article ID: {article_id}",
        f"Journal: {journal}",
    ]
    for label, name in (
        ("Author", "creator"),
        ("Abstract", "description"),
        ("DOI", "relation"),
        ("Source URL", "identifier"),
    ):
        values = _texts(root, name)
        if label == "Source URL":
            values = [value for value in values if value.rstrip("/") == target.rstrip("/")]
        values = [value for value in values if value != expected]
        if values:
            lines.append(f"{label}: {values[0]}")
    lines.append(f"Source URL: {target}")
    return "\n".join(lines)


def _get_record(url: str, timeout: float) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "text/xml"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw, status = response.read(_MAX_BODY + 1), int(response.status)
    if status != 200 or not raw or len(raw) > _MAX_BODY:
        return ""
    return raw.decode("utf-8", "replace")


def fetch_text(url: str, *, timeout: float = 10.0) -> str | None:
    scoped = parse_article(url)
    if scoped is None:
        return None
    host, journal, article_id = scoped
    query = urllib.parse.urlencode(
        {
            "verb": "GetRecord",
            "metadataPrefix": "oai_dc",
            "identifier": _identifier(host, article_id),
        }
    )
    endpoint = f"{_endpoint(host, journal)}?{query}"
    try:
        xml = _get_record(endpoint, timeout)
    except (OSError, ValueError, urllib.error.URLError):
        return None
    return render(xml, url)
