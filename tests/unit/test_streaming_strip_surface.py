"""Streaming strip at the extract entry: one pass, JSON-LD kept.

Unique basename so it cannot collide with a parallel lane's tests.
"""
from __future__ import annotations

import pytest

from crawl.adapters import extract as E
from crawl.adapters.extract import TrafilaturaExtractPort

URL = "https://example.com/copper-fittings"

# One noise-heavy page: prose for the scored surface, four strip targets, and
# one JSON-LD block the structured module must still read.
_PAGE = (
    "<html><head><title>Copper fittings guide</title>"
    '<script type="application/ld+json">'
    '{"@context":"https://schema.org","@type":"Article",'
    '"headline":"Copper fittings guide","author":{"name":"Ada"}}'
    "</script>"
    "<style>.price{color:red}</style></head><body>"
    "<h1>Copper fittings guide</h1>"
    "<p>Use lead-free solder when joining copper pipe fittings.</p>"
    "<script>window.__hydration = {payload: 1};</script>"
    "<noscript><p>Enable JavaScript</p></noscript>"
    '<svg viewBox="0 0 10 10"><text>logo</text></svg>'
    "</body></html>"
)


def test_strip_fires_once_per_extract(monkeypatch: pytest.MonkeyPatch) -> None:
    real = E._strip_noise
    calls: list[int] = []

    def counted(html: str) -> str:
        calls.append(len(html))
        return real(html)

    monkeypatch.setattr(E, "_strip_noise", counted)
    TrafilaturaExtractPort().extract(_PAGE.encode(), URL)
    assert len(calls) == 1


def test_json_ld_survives_strip_and_still_extracts() -> None:
    stripped = E._strip_noise(_PAGE)
    assert 'type="application/ld+json"' in stripped
    assert "window.__hydration" not in stripped
    assert ".price{color:red}" not in stripped
    assert "Enable JavaScript" not in stripped
    assert "<svg" not in stripped

    record = TrafilaturaExtractPort().extract(_PAGE.encode(), URL)
    nodes = record.fields.get("structured_data") or []
    assert nodes and any(node.get("headline") == "Copper fittings guide" for node in nodes)


def test_strip_floor_keeps_the_page_when_an_unclosed_script_swallows_it() -> None:
    """An unclosed <script> makes the parser treat the rest of the page as its
    text, so lol-html strips nearly everything (measured: a Wikipedia variant
    stripped to 0.2% and the extraction returned a stub). The floor returns
    the input instead, and the extraction recovers."""
    from crawl.adapters.extract import _strip_noise

    body = "<p>" + "real article prose here. " * 200 + "</p>"
    # the unclosed script swallows the body in the parser's view
    page = "<html><head></head><body><script>var x = 1;" + body + "</body></html>"
    stripped = _strip_noise(page)
    assert stripped == page  # the floor: the strip would have swallowed the prose
    # a well-formed page still strips
    wellformed = "<html><body><script>var x = 1;</script>" + body + "</body></html>"
    assert "<script" not in _strip_noise(wellformed)
