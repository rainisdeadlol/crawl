"""The exact-recovery adapters' pure gates and their guarded fetch paths.

Both adapters are deliberately conservative: an exact URL match, then a
validated fetch that returns None on anything unexpected. These tests pin
the gates (the cheap, deterministic half) and the fetch's refusal branches
with the network stubbed, so the coverage of the real decision paths is
honest without any live traffic.
"""
from __future__ import annotations

import io
import urllib.error

from crawl.adapters import academia_pdf, bernama_route


class _FakeResponse(io.BytesIO):
    def __init__(self, data: bytes, url: str, status: int = 200) -> None:
        super().__init__(data)
        self._url = url
        self.status = status

    def geturl(self) -> str:
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


# --- the gates -------------------------------------------------------------


def test_academia_parse_doi_exact_match_and_rejects():
    good = f"https://www.academia.edu/181785346/{academia_pdf._SLUG}"
    assert academia_pdf.parse_doi(good) == academia_pdf._DOI
    assert academia_pdf.parse_doi(good + "/") == academia_pdf._DOI
    assert academia_pdf.parse_doi("https://www.academia.edu/other/paper") is None
    assert academia_pdf.parse_doi("https://example.com/181785346/" + academia_pdf._SLUG) is None
    assert academia_pdf.parse_doi("") is None


def test_bernama_parse_id_gate():
    assert bernama_route.parse_id("https://www.bernama.com/en/news.php?id=12345") == "12345"
    assert bernama_route.parse_id("https://bernama.com/x?id=9999") == "9999"
    assert bernama_route.parse_id("https://www.bernama.com/en/news.php?id=12") is None  # too short
    assert bernama_route.parse_id("https://www.bernama.com/en/news.php?id=123&id=456") is None  # two
    assert bernama_route.parse_id("https://www.bernama.com/en/news.php") is None
    assert bernama_route.parse_id("https://example.com/?id=12345") is None


# --- the fetch refusals ----------------------------------------------------


def test_academia_fetch_rejects_non_matching_url(monkeypatch):
    def never(*_a, **_k):  # pragma: no cover - must not be reached
        raise AssertionError("network attempted for a non-matching URL")

    monkeypatch.setattr(urllib.request, "urlopen", never)
    assert academia_pdf.fetch_text("https://example.com/x") is None


def test_academia_fetch_network_error_returns_none(monkeypatch):
    def boom(*_a, **_k):
        raise urllib.error.URLError("down")

    monkeypatch.setattr(urllib.request, "urlopen", boom)
    good = f"https://www.academia.edu/181785346/{academia_pdf._SLUG}"
    assert academia_pdf.fetch_text(good) is None


def test_bernama_fetch_rejects_redirect_and_non_200(monkeypatch):
    target = "https://bernama.com/en/news.php?id=12345"
    monkeypatch.setattr(
        urllib.request, "urlopen", lambda *_a, **_k: _FakeResponse(b"<html></html>", target + "/other")
    )
    assert bernama_route.fetch_text("https://www.bernama.com/en/news.php?id=12345") is None
    monkeypatch.setattr(
        urllib.request, "urlopen", lambda *_a, **_k: _FakeResponse(b"<html></html>", target, status=500)
    )
    assert bernama_route.fetch_text("https://www.bernama.com/en/news.php?id=12345") is None


def test_bernama_fetch_short_or_unbranded_text_returns_none(monkeypatch):
    target = "https://bernama.com/en/news.php?id=12345"
    page = b"<html><head><title>Short</title></head><body><p>tiny</p></body></html>"
    monkeypatch.setattr(urllib.request, "urlopen", lambda *_a, **_k: _FakeResponse(page, target))
    assert bernama_route.fetch_text("https://www.bernama.com/en/news.php?id=12345") is None


def test_bernama_fetch_accepts_branded_long_text(monkeypatch):
    target = "https://bernama.com/en/news.php?id=12345"
    para = "BERNAMA reports on a real event with substantial detail and named sources. "
    page = (
        "<html><head><title>Bernama story</title></head><body><article><h1>Bernama story</h1>"
        + "".join(f"<p>{para} Paragraph {i} adds its own words about the event.</p>" for i in range(8))
        + "</article></body></html>"
    ).encode()
    monkeypatch.setattr(urllib.request, "urlopen", lambda *_a, **_k: _FakeResponse(page, target))
    got = bernama_route.fetch_text("https://www.bernama.com/en/news.php?id=12345")
    assert got is not None and got.startswith("Bernama story")
