"""Region-internal catalog boilerplate and over-shipping cuts.

Red-first fixtures for the four cuts measured on the budget subset
(210-page benchmark dev subset). Each test pins one loss-aware-extraction behavior.
"""

from __future__ import annotations

import json

from lxml import html as lxml_html

import crawl.adapters.extract as extract_adapter
from crawl._internal.structured_blocks import supporting_blocks
from crawl.adapters.extract import TrafilaturaExtractPort

_LABEL = "[route data]"


def _page() -> bytes:
    return b"<html><head><title>t</title></head><body><p>hello world content</p></body></html>"


def test_shell_fusion_skips_shell_over_the_cap(monkeypatch) -> None:
    # 1600 chars: over the 1024 cap, under the old 8192 cap. Fusion must
    # refuse it. The monkeypatched shell is the same seam the existing
    # over-long-shell regression test uses.
    monkeypatch.setattr(extract_adapter, "_site_shell_text", lambda html: "navword " * 200)
    record = TrafilaturaExtractPort().extract(_page(), "http://test.example/page")
    assert "navword" not in record.text

    # The cap is a skip gate, not a feature removal: a short shell still fuses.
    monkeypatch.setattr(
        extract_adapter, "_site_shell_text", lambda html: "nav alpha nav beta nav gamma"
    )
    record = TrafilaturaExtractPort().extract(_page(), "http://test.example/page")
    assert "nav alpha nav beta nav gamma" in record.text


def test_route_data_append_is_bounded() -> None:
    paragraphs = "".join(
        f"<p>Article sentence number {i} carries ordinary reporting words about "
        "the investigation and its documented findings.</p>"
        for i in range(60)
    )
    route_strings = [
        (
            f"Hydration caption number {i} the static shell never renders and the "
            "server compiled into the page payload before delivery to the client."
        )
        for i in range(12)
    ]
    payload = {"props": {"pageProps": {"captions": route_strings}}}
    html = (
        "<html><head><title>Report</title></head><body><article>"
        f"{paragraphs}"
        "</article>"
        f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(payload)}</script>'
        "</body></html>"
    )

    record = TrafilaturaExtractPort().extract(html.encode(), "https://report.test/story")

    assert _LABEL in record.text, "labelled route data must keep shipping"
    tail = record.text.split(_LABEL, 1)[1].strip()
    # The append is a bounded supplement: 250 chars of fresh route prose.
    assert len(tail) <= 250


def test_deepbody_recovery_skips_long_extractions_on_a_large_dom(monkeypatch) -> None:
    calls: list[int] = []

    def spy(text: str, html: str, document=None) -> str:
        calls.append(len(text))
        return text

    monkeypatch.setattr(extract_adapter.deepbody, "extend", spy)

    TrafilaturaExtractPort().extract(_page(), "http://test.example/page")
    assert calls, "a short extraction still gets deep-body recovery"

    calls.clear()
    paragraphs = "".join(
        f"<p>Filler sentence number {i} about an ordinary documented topic and its "
        "findings for the reader today.</p>"
        for i in range(900)
    )
    long_page = (
        b"<html><head><title>long</title></head><body><article><p>"
        + b"word " * 2000
        + f"</p>{paragraphs}</article></body></html>".encode()
    )
    assert len(long_page) > extract_adapter._DEEPBODY_SKIP_MIN_HTML
    TrafilaturaExtractPort().extract(long_page, "http://test.example/long")
    assert not calls, "on a large DOM the windows are region-internal scaffolding"


def test_deepbody_recovery_still_runs_on_a_small_dom(monkeypatch) -> None:
    """A long extraction on a small page is a nav dump, not a mega-DOM dump."""
    calls: list[int] = []

    def spy(text: str, html: str, document=None) -> str:
        calls.append(len(text))
        return text

    monkeypatch.setattr(extract_adapter.deepbody, "extend", spy)

    long_page = (
        b"<html><head><title>long</title></head><body><article><p>"
        + b"word " * 2000
        + b"</p></article></body></html>"
    )
    assert len(long_page) < extract_adapter._DEEPBODY_SKIP_MIN_HTML
    TrafilaturaExtractPort().extract(long_page, "http://test.example/small-long")
    assert calls, "recovery must still run when the DOM is small"


def test_supporting_blocks_stay_within_the_char_budget() -> None:
    navs = "".join(
        f'<nav class="menu{i}">'
        + "".join(f'<a href="/{i}{j}">Section {i} item {j} label destination</a>' for j in range(5))
        + "</nav>"
        for i in range(6)
    )
    html = f"<html><body><main><p>primary prose</p></main>{navs}</body></html>"

    support = supporting_blocks(lxml_html.fromstring(html), "#nonexistent")
    total = sum(len(str(b.get("text", ""))) for b in support)

    assert support, "supporting content still ships when the page carries it"
    assert total <= 500
