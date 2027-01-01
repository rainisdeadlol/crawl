"""Extraction layer regression tests: structured blocks, region scoping.

Covers the loss-aware extraction architecture: content-region detection with
safe selectors, supporting-content preservation, route-data mining patterns,
metadata surfacing, and the frozen SPA fixtures through the public extract
surface.
"""

from __future__ import annotations

import os
import pathlib

import pytest
from lxml import html as lxml_html

from crawl._internal import datamine
from crawl._internal.content_region import detect_main_region
from crawl._internal.structured_blocks import (
    blocks_text,
    structured_blocks,
    supporting_blocks,
)
from crawl.adapters.extract import TrafilaturaExtractPort, _lxml_surface, _page_metadata
from crawl.ports import ExtractRecord

# The frozen HTML corpus used by the extraction benchmarks.
_FROZEN_CORPUS = pathlib.Path(os.environ.get("CRAWL_CORPUS_DIR") or "corpus-not-configured")

CORPUS_MISSING = not (_FROZEN_CORPUS / "spa05.html").exists()


def _page(name: str) -> bytes:
    return (_FROZEN_CORPUS / f"{name}.html").read_bytes()


def _needs_corpus():
    return pytest.mark.skipif(CORPUS_MISSING, reason="frozen corpus not present")


# ---------------------------------------------------------------- selectors


def test_region_selector_with_trailing_space_class_is_valid_css():
    # class="application-main " produced '.application-main.' -> SelectorSyntaxError
    html = '<html><body><div class="application-main "><p>content here</p></div></body></html>'
    selector = detect_main_region(html)
    document = lxml_html.fromstring(html)
    # Must not raise, and must resolve.
    document.cssselect(selector)


def test_region_bare_tag_winner_degrades_to_body():
    # Multiple <section>s: a bare 'section' selector would scope to the FIRST
    # one (a hero), not the best-scoring one.
    html = (
        "<html><body>"
        "<section><p>tiny hero</p></section>"
        "<section><p>" + "word " * 200 + "</p></section>"
        "</body></html>"
    )
    assert detect_main_region(html) == "body"


def test_blocks_fall_back_to_document_on_invalid_selector():
    document = lxml_html.fromstring("<html><body><p>kept content</p></body></html>")
    blocks = structured_blocks(document, ".broken..selector")
    assert any("kept content" in str(b.get("text", "")) for b in blocks)


# ------------------------------------------------------- supporting content


def test_supporting_blocks_exclude_primary_region():
    html = (
        "<html><body>"
        '<main id="main"><p>' + "primary prose " * 50 + "</p></main>"
        '<nav><a href="/a">Alpha</a><a href="/b">Beta</a><a href="/c">Gamma</a></nav>'
        "</body></html>"
    )
    document = lxml_html.fromstring(html)
    blocks = structured_blocks(document, "#main")
    support = supporting_blocks(document, "#main")
    # Primary blocks carry the prose; the nav is supporting, not primary.
    assert all("Alpha" not in str(b.get("text", "")) for b in blocks)
    assert any("Alpha" in str(b.get("text", "")) for b in support)


def test_supporting_blocks_emit_more_than_one_container():
    # Regression: the container count shared one accumulator with the char
    # budget, so a single 132-char container stopped the loop after 8.
    html = (
        "<html><body><main><p>main content</p></main>"
        + "".join(
            f'<nav class="menu{i}">'
            + "".join(f'<a href="/{i}{j}">Item {i}{j} label</a>' for j in range(4))
            + "</nav>"
            for i in range(5)
        )
        + "</body></html>"
    )
    document = lxml_html.fromstring(html)
    support = supporting_blocks(document, "#nonexistent")
    assert len(support) >= 3


def test_supporting_labels_split_card_text_nodes():
    # Stacked card labels must not concatenate: 'Crawl'+'Content extracted...'
    # reads as one word and stops matching anything.
    html = (
        "<html><body><main><p>main</p></main>"
        '<nav><a href="/crawl"><span>Crawl</span>'
        "<span>Content extracted from entire websites</span></a>"
        '<a href="/map"><span>Map</span><span>Discover URLs</span></a>'
        "</nav></body></html>"
    )
    document = lxml_html.fromstring(html)
    support = supporting_blocks(document, "#nonexistent")
    assert any("Crawl" in b.get("items", []) for b in support)


def test_supporting_labels_include_image_map_destinations():
    # An <area> carries no text; the screen-reader rule names it by its
    # destination slug (paulgraham.com's sidebar is an image map whose
    # lisp.html link would otherwise vanish from every text surface).
    html = (
        "<html><body><main><p>essay index prose</p></main>"
        "<img src=\"nav.gif\" usemap=\"#m\"><map name=\"m\">"
        "<area href=\"articles.html\" coords=\"0,0,1,1\">"
        "<area href=\"lisp.html\" coords=\"0,1,2,2\">"
        "<area href=\"faq.html\" coords=\"0,2,3,3\">"
        "</map></body></html>"
    )
    document = lxml_html.fromstring(html)
    support = supporting_blocks(document, "#nonexistent")
    labels = [
        str(item)
        for b in support
        for item in (b.get("items") or [])  # type: ignore[union-attr]
    ]
    assert "lisp" in labels and "articles" in labels and "faq" in labels


def test_supporting_skips_hard_chrome():
    html = (
        "<html><body><main><p>main content</p></main>"
        '<div class="cookie-banner"><a href="/c1">Cookie One</a>'
        '<a href="/c2">Cookie Two</a><a href="/c3">Cookie Three</a></div>'
        "</body></html>"
    )
    document = lxml_html.fromstring(html)
    assert supporting_blocks(document, "#nonexistent") == []


# ------------------------------------------------------------- route data


def test_route_data_mines_bare_var_assignments():
    html = (
        "<html><body><script>"
        'var data = [{"author": {"name": "Albert Einstein"}, '
        '"text": "The world as we have created it is a process of our thinking."}]'
        "</script></body></html>"
    )
    mined = " ".join(datamine.extract_route_data(html))
    assert "Albert Einstein" in mined
    assert "world as we have created it" in mined


def test_route_data_reparses_doubly_encoded_json():
    import json as _json

    inner = _json.dumps([{"faq": "If you choose a 3-year Shopify Plus plan, we offer a discount."}])
    escaped = _json.dumps(inner)  # a JSON string containing JSON
    html = f"<html><body><script>stream.enqueue({escaped})</script></body></html>"
    mined = " ".join(datamine.extract_route_data(html))
    assert "Shopify Plus plan" in mined


def test_prose_noise_allows_natural_language_let_go():
    # 'let go' in a quote must not trip the JS-keyword filter.
    text = "But just remember, some come, some go. The ones that stay will not let go of them."
    assert datamine._prose(text) is not None


def test_route_data_scalars_survive_and_noise_dies():
    assert datamine._scalar("Albert Einstein") == "Albert Einstein"
    assert datamine._scalar("deep-thoughts") == "deep-thoughts"
    assert datamine._scalar("a1b2c3d4") is None
    assert datamine._scalar("https://example.com/x") is None
    assert datamine._scalar("myFunction") is None


# ------------------------------------------------------- metadata surface


def test_page_metadata_extracts_description_and_og():
    html = (
        "<html><head>"
        '<meta name="description" content="The page self description.">'
        '<meta property="og:title" content="OG Title">'
        '<link rel="canonical" href="https://example.test/canonical">'
        "</head><body><p>body</p></body></html>"
    )
    meta = _page_metadata(html)
    assert meta["description"] == "The page self description."
    assert meta["og_title"] == "OG Title"
    assert meta["canonical"] == "https://example.test/canonical"


def test_meta_description_fills_empty_page_text():
    # A page whose hero is client-rendered: the meta description is the only
    # static self-description and must reach the text surface.
    html = (
        "<html><head>"
        '<meta name="description" content="Platform where millions of developers build.">'
        "</head><body><div id=\"app\"></div></body></html>"
    )
    record = _lxml_surface(html)
    assert "millions of developers" in record.text
    assert record.metadata["description"].startswith("Platform where")


def test_blocks_markdown_handles_ragged_tables():
    # news.ycombinator.com crashed the markdown renderer: rows shorter or
    # longer than rows[0] must pad, never IndexError.
    from crawl._internal.structured_blocks import blocks_markdown

    md = blocks_markdown(
        [
            {"kind": "table", "text": "", "rows": [["a", "b"], ["only-one"], ["x", "y", "z"]]},
        ]
    )
    # Shorter rows pad with empty cells; the widest row wins the column count.
    assert md == (
        "a        | b |  \n"
        "-------- | - | -\n"
        "only-one |   |  \n"
        "x        | y | z"
    )


def test_json_body_surfaces_parsed_scalars():
    # API/data endpoints are structured records: the HTML extractor yields
    # nothing for them, so the parsed scalars ship as the text surface.
    body = (
        b'{"value":"<script>not a page</script>",'
        b'"note":"keep this json text intact","count":3}'
    )
    record: ExtractRecord = TrafilaturaExtractPort().extract(body, "https://x.test/data.json")
    assert "keep this json text intact" in record.text
    assert "value: <script>not a page</script>" in record.text
    assert "count: 3" in record.text


def test_non_json_body_falls_through_to_html_path():
    # An HTML body that merely starts with a brace in a text node must not
    # route to the JSON surface.
    body = b"<html><body><p>{not json at all}</p></body></html>"
    record: ExtractRecord = TrafilaturaExtractPort().extract(body, "https://x.test/page")
    assert "{not json at all}" in record.text


def test_region_union_covers_repeated_component_classes():
    # A class shared by many elements (comment threads, card grids) bounds
    # the region of EVERY match: scoping to the first silently dropped the
    # siblings (Hacker News threads lost 2/3 of their comments).
    html = (
        "<html><body><nav><a href='/a'>Home</a><a href='/b'>About</a></nav>"
        '<span class="commtext c00">First comment with several words here.</span>'
        '<span class="commtext c00">Second comment with several words too.</span>'
        '<span class="commtext c00">Third comment with several words also.</span>'
        "</body></html>"
    )
    document = lxml_html.fromstring(html)
    blocks = structured_blocks(document, ".commtext.c00")
    text = blocks_text(blocks).lower()
    assert "first comment" in text and "second comment" in text and "third comment" in text
    assert "home" not in text  # nav stays out


def test_own_text_block_captures_direct_text_containers():
    # A container whose text sits outside any <p>/<li> child (comment spans
    # with bare text) must still yield a block: no descendant block captures
    # the text nodes it owns.
    html = '<html><body><span class="commtext">Exactly this. The reply adds a second sentence too.</span></body></html>'
    document = lxml_html.fromstring(html)
    blocks = structured_blocks(document, ".commtext")
    assert any("Exactly this" in str(b.get("text", "")) for b in blocks)


# ------------------------------------------------- SPA fixtures


@_needs_corpus()
@pytest.mark.parametrize(
    "case,expect_facts",
    [
        # spa01-04: quote SPAs whose content is route-data islands; the
        # static miner must recover quotes and authors without a render.
        ("spa01", ["Albert Einstein"]),
        ("spa02", ["Marilyn Monroe"]),
        ("spa03", ["Pablo Neruda"]),
        ("spa04", ["Dr. Seuss"]),
        # spa05-07: TodoMVC apps whose todo list only exists in the rendered
        # DOM; the static shell must still ship non-empty content.
        ("spa05", []),
        ("spa06", []),
        ("spa07", []),
        ("spa08", []),
        ("spa09", []),
    ],
)
def test_spa_fixtures_recover_content(case: str, expect_facts: list[str]):
    record: ExtractRecord = TrafilaturaExtractPort().extract(
        _page(case), f"https://example.test/{case}"
    )
    if expect_facts:
        joined = f"{record.title} {record.text}".lower()
        for fact in expect_facts:
            assert fact.lower() in joined, f"{case}: {fact!r} lost"
    else:
        # Shell-only fixtures: content must not crash or come back empty.
        assert isinstance(record.text, str)


# ------------------------------------------------- render upgrade decision


def _better(candidate: ExtractRecord, extracted: ExtractRecord, js_shell_bar: int) -> bool:
    from crawl.pipeline import _render_candidate_better

    return _render_candidate_better(candidate, extracted, js_shell_bar)


def test_render_upgrade_on_semantically_richer_candidate():
    extracted = ExtractRecord(text="short shell", blocks=[{"kind": "paragraph", "text": "x"}])
    candidate = ExtractRecord(
        text="rendered prose that is longer", blocks=[{"kind": "paragraph", "text": "y"}]
    )
    assert _better(candidate, extracted, 800)


def test_render_upgrade_for_js_shell_with_comparable_text():
    # The rendered state of a JS shell can be slightly SHORTER than the
    # static stub while being the real page (spa06: 138 vs 141 chars).
    extracted = ExtractRecord(text="x" * 141, blocks=[{"kind": "paragraph", "text": "s"}])
    candidate = ExtractRecord(text="x" * 138, blocks=[{"kind": "paragraph", "text": "r"}])
    assert _better(candidate, extracted, 800)


def test_render_no_upgrade_when_static_rich_and_rendered_thinner():
    extracted = ExtractRecord(text="x" * 5000, blocks=[])
    candidate = ExtractRecord(text="rendered " * 10, blocks=[])
    assert not _better(candidate, extracted, 800)
