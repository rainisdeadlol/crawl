"""Crossref DOI recovery: exact DOI identity, substantive metadata, no guessing."""
from __future__ import annotations

import io
import json
import urllib.request

from crawl.adapters import crossref


class _Response(io.BytesIO):
    def __init__(self, payload: dict, status: int = 200) -> None:
        super().__init__(json.dumps(payload).encode())
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_parse_doi_reads_path_and_query_forms():
    assert crossref.parse_doi("https://www.science.org/doi/10.1126/science.275.5297.213") == "10.1126/science.275.5297.213"
    assert crossref.parse_doi("http://jeehp.org/DOIx.php?id=10.3352/jeehp.2026.23.36") == "10.3352/jeehp.2026.23.36"
    assert crossref.parse_doi("https://example.test/no-doi") is None


def test_fetch_text_requires_exact_doi(monkeypatch):
    seen = {}

    def fake(req, timeout=None):
        seen["url"] = req.full_url
        return _Response({"message": {"DOI": "10.1/other", "title": ["Wrong paper"]}})

    monkeypatch.setattr(urllib.request, "urlopen", fake)
    out = crossref.fetch_text("https://journal.test/doi/10.1000/wanted", timeout=5)
    assert out is None
    assert "10.1000%2Fwanted" in seen["url"] or "10.1000/wanted" in seen["url"]


def test_fetch_text_returns_substantive_metadata(monkeypatch):
    work = {
        "DOI": "10.1126/science.275.5297.213",
        "title": ["A paper about biological science"],
        "author": [{"given": "Ada", "family": "Lovelace"}],
        "abstract": "<p>This abstract describes the experiment and its measured result.</p>",
        "container-title": ["Science"],
        "published-print": {"date-parts": [[1997, 1, 10]]},
    }

    monkeypatch.setattr(
        urllib.request, "urlopen",
        lambda req, timeout=None: _Response({"message": work}),
    )
    out = crossref.fetch_text(
        "https://www.science.org/doi/10.1126/science.275.5297.213", timeout=5
    )
    assert out is not None
    assert "10.1126/science.275.5297.213" in out
    assert "A paper about biological science" in out
    assert "Ada Lovelace" in out
    assert "abstract" in out.lower()


def test_fetch_text_never_raises_on_bad_payload(monkeypatch):
    monkeypatch.setattr(
        urllib.request, "urlopen",
        lambda req, timeout=None: _Response({"status": "failed"}),
    )
    assert crossref.fetch_text("https://journal.test/doi/10.1/wanted", timeout=5) is None


def test_fetch_text_rejects_oversized_payload(monkeypatch):
    class Big(io.BytesIO):
        status = 200

        def __init__(self):
            super().__init__(b"x" * 3_000_000)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=None: Big())
    assert crossref.fetch_text("https://journal.test/doi/10.1/wanted", timeout=5) is None


def test_fetch_text_recovers_doi_before_publisher_article_suffix(monkeypatch):
    import urllib.request

    wanted = "10.1162/COLI.a.651"
    seen = []

    def fake(req, timeout=None):
        seen.append(req.full_url)
        if req.full_url.endswith(wanted):
            return _Response({"message": {
                "DOI": wanted,
                "title": ["A survey of knowledge distillation"],
                "author": [{"given": "Ada", "family": "Lovelace"}],
                "abstract": "<p>This survey compares distillation methods across model families.</p>",
            }})
        return _Response({"status": "failed"})

    monkeypatch.setattr(urllib.request, "urlopen", fake)
    url = (
        "https://direct.mit.edu/coli/article/doi/10.1162/COLI.a.651/"
        "139042/KD4MT-A-Survey-of-Knowledge-Distillation-for"
    )
    out = crossref.fetch_text(url, timeout=5)
    assert out is not None
    assert wanted in out
    assert seen[-1].endswith(wanted)


def test_fetch_text_rejects_unverified_suffix_prefix(monkeypatch):
    import urllib.request

    monkeypatch.setattr(
        urllib.request, "urlopen",
        lambda req, timeout=None: _Response({"message": {
            "DOI": "10.1162", "title": ["Wrong parent record"],
        }}),
    )
    url = (
        "https://direct.mit.edu/coli/article/doi/10.1162/COLI.a.651/"
        "139042/KD4MT-A-Survey"
    )
    assert crossref.fetch_text(url, timeout=5) is None


def test_parse_doi_reads_bare_query_value():
    assert crossref.parse_doi(
        "http://www.thieme-connect.de/DOI/DOI?10.1055/s-0046-1829345"
    ) == "10.1055/s-0046-1829345"
