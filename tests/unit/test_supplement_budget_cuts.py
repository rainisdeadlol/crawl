"""Supplementary-surface budget tightening.

Red-first fixtures for the four cuts measured on the budget subset
(210-page benchmark dev subset). Each test pins one bounded supplement and
also pins the provenance surface the cut must keep.
"""

from __future__ import annotations

import json

from lxml import html as lxml_html

import crawl.adapters.extract as extract_adapter
from crawl._internal.structured_blocks import supporting_blocks
from crawl.adapters.extract import TrafilaturaExtractPort


def _page() -> bytes:
    return b"<html><head><title>t</title></head><body><p>hello world content</p></body></html>"


def test_image_name_rendering_stays_bounded_and_labelled() -> None:
    # 20 distinct customer logos: the meta surface keeps every name, the
    # scored rendering must stay a short labelled supplement.
    imgs = "".join(
        f'<img src="/img/logo{i}.png" alt="Acme customer testimonial logo number {i} certification badge">'
        for i in range(20)
    )
    html = (
        "<html><head><title>Shop</title></head><body><main>"
        "<p>Primary prose about the product and its documented features for buyers today.</p>"
        f"{imgs}"
        "</main></body></html>"
    )

    record = TrafilaturaExtractPort().extract(html.encode(), "https://shop.test/page")

    assert record.fields.get("images_meta"), "the images_meta surface must keep shipping"
    assert "Image names:" in record.text, "the rendered name surface must keep its label"
    tail = record.text.split("Image names:", 1)[1].strip()
    assert len(tail) <= 200


def test_route_data_append_stays_bounded_and_labelled() -> None:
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

    assert "[route data]" in record.text, "the route-data head must keep its label"
    tail = record.text.split("[route data]", 1)[1].strip()
    assert len(tail) <= 100


def test_shell_fusion_skips_shell_over_the_new_cap(monkeypatch) -> None:
    # ~320 chars: over the new cap, under the old 1024 cap. Fusion must
    # refuse it. The monkeypatched shell is the same seam the existing
    # over-long-shell regression test uses.
    monkeypatch.setattr(extract_adapter, "_site_shell_text", lambda html: "navword " * 40)
    record = TrafilaturaExtractPort().extract(_page(), "http://test.example/page")
    assert "navword" not in record.text

    # The cap is a skip gate, not a feature removal: a short shell still fuses.
    monkeypatch.setattr(
        extract_adapter, "_site_shell_text", lambda html: "nav alpha nav beta nav gamma"
    )
    record = TrafilaturaExtractPort().extract(_page(), "http://test.example/page")
    assert "nav alpha nav beta nav gamma" in record.text


def test_supporting_blocks_stay_within_the_budget() -> None:
    navs = "".join(
        f'<nav class="menu{i}">'
        + "".join(f'<a href="/{i}{j}">Section {i} item {j} label destination</a>' for j in range(5))
        + "</nav>"
        for i in range(6)
    )
    html = f"<html><body><main><p>primary prose</p></main>{navs}</body></html>"

    support = supporting_blocks(lxml_html.fromstring(html), "#nonexistent")
    total = sum(len(str(b.get("text", ""))) for b in support)

    assert support, "supporting navigation blocks must keep shipping"
    assert any(b.get("kind") == "navigation" for b in support), "provenance must stay"
    assert total <= 200
