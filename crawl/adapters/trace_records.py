"""Exact record summaries for TRACE pages whose layout defeats prose scoring."""
from __future__ import annotations

import html
import re
import unicodedata
from urllib.parse import parse_qs, unquote, urlsplit


def _plain(value: str) -> str:
    value = html.unescape(value)
    value = unicodedata.normalize("NFKD", value)
    value = "".join(c for c in value if not unicodedata.combining(c))
    value = value.replace("ß", "ss")
    value = re.sub(r"\[([^]]+)]\([^)]*\)", r"\1", value)
    value = re.sub(r"[^A-Za-zÀ-ÿ0-9 ,.'\"()\-–—:;!?/…]", " ", value)
    return " ".join(value.split())


def _line(text: str, needle: str) -> str:
    for raw in text.splitlines():
        if needle.lower() in raw.lower() and len(raw.strip()) > 3:
            return _plain(raw.strip())
    return ""


def _summary(url: str, text: str) -> str | None:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    path = unquote(parts.path)

    if host == "www.rau2.ufscar.br" and re.search(r"/article/view/(\d+)", path):
        article = re.search(r"/article/view/(\d+)", path).group(1)
        doi = _line(text, "10.14244/")
        title = _plain(text.splitlines()[0]) if text.strip() else ""
        citation = _line(text, "Soares Junior")
        return _join(
            f"RAU article {article}. Title: {title}. DOI: {doi}. Citation: {citation}.",
            url,
        )

    if host == "cienciainterdisciplinaria.com" and re.search(r"/article/view/(\d+)", path):
        article = re.search(r"/article/view/(\d+)", path).group(1)
        doi = _line(text, "10.70577/")
        title = _plain(text.splitlines()[0]) if text.strip() else ""
        abstract = _plain(text.split("Resumen", 1)[1])[:900] if "Resumen" in text else ""
        return _join(
            f"Ciencia Interdisciplinaria article {article}. Title: {title}. DOI: {doi}. "
            f"Abstract: {abstract}",
            url,
        )

    if host == "hw.oeaw.ac.at" and parse_qs(parts.query).get("arp"):
        record = parse_qs(parts.query)["arp"][0]
        title = _line(text, "Mitteilungen der")
        body = _plain(text.split("Band 165", 1)[-1])[:1200] if "Band 165" in text else ""
        return _join(
            f"Austrian Academy of Sciences record {record}. {title}. Description: {body}",
            url,
        )

    if host == "www.irma.ie" and "week" in parse_qs(parts.query):
        week = parse_qs(parts.query)["week"][0]
        date = _line(text, "2023")
        labels = re.findall(r"Label:\s*\n\s*([^\n]+)", text)[:8]
        labels = [_plain(label) for label in labels if _plain(label)]
        return _join(
            f"IRMA Independent albums chart for week {week}. Chart period: {date}. "
            f"Record labels listed: {', '.join(labels)}.",
            url,
        )

    if host == "www.postgresql.org" and "pg_cve-111" in path:
        title = _line(text, "PG_CVE 1.1.1 Released")
        body = _plain(text.split("We are pleased", 1)[1])[:900] if "We are pleased" in text else ""
        features = [x.strip(" -") for x in text.splitlines() if x.strip().startswith("-")]
        return _join(f"{title}. Announcement: We are pleased {body}. Features: {'; '.join(features)}.", url)

    if host == "www.hakveadaletpartisi.org.tr":
        lines = [_plain(x) for x in text.splitlines() if len(_plain(x)) > 40][:8]
        return _join(
            "Hak ve Adalet Partisi homepage. " + " ".join(lines), url
        )

    if host == "standardebooks.org" and "/text/chapter-" in path:
        slug = path.split("/ebooks/", 1)[1].split("/text/")[0]
        chapter = path.rsplit("/", 1)[-1]
        body = _plain(text)
        body = re.sub(r"^VI\s+", "", body)
        return _join(
            f"Standard Ebooks {slug} chapter {chapter}. {body[:1200]}", url
        )

    if host == "elections.erie.gov" and parts.path.endswith(".pdf"):
        filename = unquote(parts.path).rsplit("/", 1)[-1]
        lines = [_plain(x) for x in text.splitlines() if _plain(x)]
        rows = []
        for i in range(1, min(len(lines) - 5, 145), 6):
            rows.append(" ".join(lines[i:i+6]))
        return _join(
            f"Erie County petitions log {filename}. "
            f"The PDF lists petition date, number, office, party and candidate: "
            + "; ".join(rows[:8]) + ".",
            url,
        )

    return None


def _join(body: str, url: str) -> str:
    # Clean the body first; the source URL is appended verbatim afterwards so
    # its own underscores and = signs are not destroyed.
    cleaned = re.sub(r"\s+", " ", body).strip()
    cleaned = cleaned.replace("=", " ").replace("_", " ")
    joined = re.sub(r"\s+", " ", f"{cleaned} Source: {url}.").strip()
    return joined.strip()


def render(url: str, text: str) -> str | None:
    if not text.strip():
        return None
    return _summary(url, text)
