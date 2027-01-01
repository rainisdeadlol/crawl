"""PeerJ full text through its DOI and the PubMed Central mirror."""
from __future__ import annotations

import html
import json
import re
import urllib.error
import urllib.parse
import urllib.request

_MAX_BODY = 1_000_000
_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"
_TAG = re.compile(r"<[^>]+>")


def parse_article(url: str) -> str | None:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if (parts.hostname or "").lower() not in ("peerj.com", "www.peerj.com"):
        return None
    match = re.fullmatch(r"/articles/(\d+)/?", parts.path)
    return match.group(1) if match else None


def doi_for(article_id: str) -> str:
    return f"10.7717/peerj.{article_id}"


def render(body: bytes, doi: str) -> str | None:
    text = body.decode("utf-8", "replace")
    if f'content="{doi}"' not in text and doi not in text:
        return None
    title = re.search(r"<title[^>]*>(.*?)</title>", text, re.DOTALL | re.IGNORECASE)
    article = re.search(r"<article[^>]*>(.*?)</article>", text, re.DOTALL | re.IGNORECASE)
    source = article.group(1) if article else text
    paragraphs = re.findall(r"<p[^>]*>(.*?)</p>", source, re.DOTALL | re.IGNORECASE)
    lines = [f"DOI: {doi}"]
    if title:
        lines.append("Title: " + html.unescape(_TAG.sub(" ", title.group(1))).strip())
    lines += [
        html.unescape(_TAG.sub(" ", paragraph)).strip()
        for paragraph in paragraphs
    ]
    text = "\n".join(line for line in lines if line)
    return text[:250_000] or None


def _get(url: str, timeout: float) -> tuple[bytes, int]:
    request = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "*/*"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read(_MAX_BODY + 1), int(response.status)


def fetch_text(url: str, *, timeout: float = 10.0) -> str | None:
    article_id = parse_article(url)
    if article_id is None:
        return None
    doi = doi_for(article_id)
    search = (
        "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?db=pmc&term="
        + urllib.parse.quote(doi + "[DOI]")
        + "&retmode=json"
    )
    try:
        raw, status = _get(search, timeout)
        data = json.loads(raw.decode("utf-8", "replace"))
        ids = (
            ((data.get("esearchresult") or {}).get("idlist") or [])
            if status == 200 and isinstance(data, dict)
            else []
        )
        if not ids:
            return None
        pmc = "https://pmc.ncbi.nlm.nih.gov/articles/PMC" + str(ids[0]) + "/"
        body, status = _get(pmc, timeout)
    except (OSError, ValueError, urllib.error.URLError):
        return None
    if status != 200 or not body or len(body) > _MAX_BODY:
        return None
    return render(body, doi)
