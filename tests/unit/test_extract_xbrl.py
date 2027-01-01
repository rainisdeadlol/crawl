"""Inline-XBRL hidden metadata must not slow or pollute extraction."""
from __future__ import annotations

from crawl.adapters.extract import TrafilaturaExtractPort
from crawl.adapters.markdown import render_markdown

VISIBLE = "Visible filing text about quarterly results and operating expenses. "
HIDDEN = "HIDDEN_XBRL_SENTINEL_DO_NOT_EXTRACT context definition "


def _xbrl_page() -> str:
    filler = VISIBLE * 9000
    return (
        "<html><head><title>Quarterly filing</title></head><body>"
        "<ix:header><ix:hidden>"
        + HIDDEN * 2000
        + "</ix:hidden></ix:header>"
        + filler
        + "</body></html>"
    )


def test_large_inline_xbrl_hidden_facts_are_not_extracted():
    page = _xbrl_page()
    assert len(page) >= 500 * 1024
    out = TrafilaturaExtractPort().extract(page.encode("utf-8"), "https://sec.test/filing.htm")
    assert "Visible filing text" in out.text
    assert "HIDDEN_XBRL_SENTINEL_DO_NOT_EXTRACT" not in out.text
    assert "HIDDEN_XBRL_SENTINEL_DO_NOT_EXTRACT" not in out.markdown


def test_markdown_renderer_strips_large_hidden_xbrl_before_extract(monkeypatch):
    from crawl.adapters import markdown as markdown_adapter

    calls = []

    def fake_engine(html, include_links, fast):
        calls.append((html, {"include_links": include_links, "fast": fast}))
        return "visible markdown"

    monkeypatch.setattr(markdown_adapter, "_markdown_engine", fake_engine)
    page = _xbrl_page()
    render_markdown(page)
    assert len(calls) == 1
    assert "HIDDEN_XBRL_SENTINEL_DO_NOT_EXTRACT" not in calls[0][0]


def test_markdown_renderer_caps_huge_inline_xbrl_input(monkeypatch):
    from crawl.adapters import markdown as markdown_adapter

    calls = []

    def fake_engine(html, include_links, fast):
        calls.append((html, {"include_links": include_links, "fast": fast}))
        return "visible markdown"

    monkeypatch.setattr(markdown_adapter, "_markdown_engine", fake_engine)
    page = (
        "<html><body><ix:header><ix:hidden>"
        + ("context " * 100)
        + "</ix:hidden></ix:header>"
        + ("visible filing prose " * 600_000)
        + "</body></html>"
    )
    assert len(page) > 8 * 1024 * 1024
    render_markdown(page)
    assert len(calls[0][0]) <= 8 * 1024 * 1024
