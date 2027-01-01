"""Loss-aware bound on supplementary-surface over-ship.

Rank-1 target: outputs that ship the whole page because the supplementary
machinery (deep-body windows, sparse-shell route replace) re-joins scaffolding
the primary extraction already covered. The cut is page-shape gated, not
language keyed: ``recovery_mode`` keeps the full budget for stub extractions
(those covering under 10% of the page's prose outside chrome) and runs a tight
budget once the extraction carries the prose. Both fixtures ship real article
prose; the cut removes only the supplementary join.
"""
from __future__ import annotations

import json

from lxml import html as lxml_html

import crawl.adapters.extract as extract_adapter
from crawl._internal.structured_blocks import recovery_mode
from crawl.adapters.extract import TrafilaturaExtractPort
from crawl.ports import ExtractRecord


def _nav_links(count: int = 10) -> str:
    return "".join(
        f'<a href="/{i}">Navigation item number {i}</a>' for i in range(1, count + 1)
    )


def _footer_links(count: int = 12) -> str:
    return "".join(
        f'<a href="/f{i}">Footer resource {i}</a>' for i in range(1, count + 1)
    )


def _seo_blocks() -> str:
    # Scaffolding the main-content extractor drops on long articles: headings
    # plus filler paragraphs, the shape deep-body windows re-join today.
    return "".join(
        f'<div class="seo-block"><h2>{title}</h2>'
        f"<p>{'keyword phrase filler ' * 40}</p>"
        f"<p>{'secondary keyword text ' * 40}</p></div>"
        for title in ("Popular searches", "Trending topics", "You may also like")
    )


def _over_ship_page() -> bytes:
    sections = "".join(
        f"<section><h2>Section {i}</h2><p>Section {i} explains the idea in plain "
        f"prose with enough detail to be useful. {'lorem ipsum dolor sit amet ' * 8}"
        f"</p></section>"
        for i in range(1, 9)
    )
    html = (
        "<html><head><title>Field Guide</title></head><body>"
        f"<nav>{_nav_links()}</nav>"
        f"<article><h1>Field Guide</h1>{sections}</article>"
        f"<aside>{_seo_blocks()}</aside>"
        f"<footer>{_footer_links()}</footer>"
        "</body></html>"
    )
    return html.encode()


def _long_reference_page() -> bytes:
    paragraphs = "".join(
        f"<p>PARA{i:02d} The report walks through the decision in full, with "
        f"numbers, caveats and the trade-offs that shaped it. {'body sentence ' * 22}"
        f"</p>"
        for i in range(1, 16)
    )
    html = (
        "<html><head><title>Long Report</title></head><body>"
        f"<nav>{_nav_links()}</nav>"
        f"<article><h1>Long Report</h1>{paragraphs}</article>"
        f"<aside>{_seo_blocks()}</aside>"
        f"<footer>{_footer_links()}</footer>"
        "</body></html>"
    )
    return html.encode()


def _article_chars(body: bytes) -> int:
    article = lxml_html.fromstring(body).xpath("//article")[0]
    return len(" ".join(article.text_content().split()))


def _thin_page(*, headings: bool, route: bool = False) -> bytes:
    # A stub extraction the swap path cannot rescue (html over the swap bound):
    # the prose stays in the DOM, so prose_chars is large and recovery_mode
    # must keep the full supplement budget. Comment padding only widens the
    # body; comments are invisible to every surface.
    if headings:
        prose = "".join(
            f'<section><h2>Recovered {label}</h2><p>RECOVERED-{label} '
            f"{label} prose words " * 60
            + "</p></section>"
            for label in ("A", "B")
        )
    else:
        prose = "<p>" + "recovered prose words " * 100 + "</p>"
    script = ""
    if route:
        route_strings = [
            ("route recovery prose " * 33)[:700] for _ in range(3)
        ] + ["route recovery prose " * 30 + "ROUTE-RECOVERY-MARKER"]
        script = (
            "<script>window.__STATE__ = "
            f"{json.dumps({'article': route_strings})};</script>"
        )
    html = (
        "<html><head><title>Shell</title></head><body><p>tiny lead</p>"
        f"{prose}{script}</body></html>"
        + "<!--" + "x" * 66_000 + "-->"
    )
    return html.encode()


def _patch_thin_primary(monkeypatch) -> None:
    # Isolate the port's supplement policy from trafilatura's own recall: the
    # primary is a stub, the page's prose is intact, so recovery must win.
    monkeypatch.setattr(
        extract_adapter,
        "_trafilatura_surface",
        lambda html, document=None: ExtractRecord(text="tiny lead"),
    )


def test_over_ship_supplements_are_capped() -> None:
    body = _over_ship_page()
    record = TrafilaturaExtractPort().extract(body, "https://sections.test/guide")

    assert len(record.text) <= _article_chars(body) + 1500, (
        "supplementary joins must not re-ship the page's scaffolding"
    )
    assert "keyword phrase filler" not in record.text, (
        "the tight budget must drop the SEO scaffolding windows"
    )
    for i in range(1, 9):
        assert f"Section {i} explains the idea" in record.text, (
            f"section {i} prose must survive the supplement cut"
        )


def test_long_reference_prose_survives_the_supplement_cut() -> None:
    body = _long_reference_page()
    record = TrafilaturaExtractPort().extract(body, "https://report.test/story")

    assert len(record.text) <= _article_chars(body) + 1500, (
        "a long reference must not drag the supplementary join along"
    )
    assert "keyword phrase filler" not in record.text, (
        "the tight budget must drop the SEO scaffolding windows"
    )
    for i in range(1, 16):
        assert f"PARA{i:02d}" in record.text, f"reference paragraph {i} must ship"


def test_thin_extraction_keeps_the_deep_body_recovery_budget(monkeypatch) -> None:
    _patch_thin_primary(monkeypatch)
    record = TrafilaturaExtractPort().extract(
        _thin_page(headings=True), "https://shell.test/app"
    )

    assert "RECOVERED-A" in record.text, "the first recovery window must ship"
    assert "RECOVERED-B" in record.text, "a stub extraction must keep both windows"
    assert len(record.text) > len("tiny lead") + 1500, (
        "recovery mode must keep the full deep-body budget"
    )


def test_recovery_mode_keeps_the_route_replace_uncapped(monkeypatch) -> None:
    _patch_thin_primary(monkeypatch)
    record = TrafilaturaExtractPort().extract(
        _thin_page(headings=False, route=True), "https://shell.test/app"
    )

    assert "ROUTE-RECOVERY-MARKER" in record.text, (
        "a stub extraction must keep the full route-data payload"
    )


def test_recovery_mode_floor() -> None:
    document = lxml_html.fromstring(
        "<html><body><nav><a>Nav</a><a>Menu</a><a>Links</a></nav>"
        "<article><h1>Title</h1><p>" + "page prose " * 200 + "</p></article>"
        "</body></html>"
    )
    prose_bit = "page prose " * 200

    # A stub cannot carry the page: recovery stays at full budget.
    assert recovery_mode(document, "tiny"), "a stub must keep the recovery budget"
    # A primary that does not carry the prose elements is not covering, even
    # when it is long (nav soup against a real body).
    assert recovery_mode(document, "nav soup " * 400), (
        "long chrome-only output must not count as covering"
    )
    # A primary that carries the prose element text is covering.
    assert not recovery_mode(document, "Title " + prose_bit), (
        "a covering extraction runs tight"
    )

    nav_only = lxml_html.fromstring(
        "<html><body><nav><a>One</a><a>Two</a><a>Three</a></nav></body></html>"
    )
    assert recovery_mode(nav_only, ""), "a page with no prose is a stub"
