"""Wave-3 subtractive block trim on chrome-heavy catalog pages.

The trim only removes newline blocks whose words the DOM groups inside
whole <a> labels. Article/documentation classifier types never reach it,
and the result is a token sub-multiset of the input.
"""
from __future__ import annotations

import re
from collections import Counter

import lxml.html as lxml_html
from test_catalog_lane import _ARTICLE_URL, _DOC_URL, _STATIC_URL, _chrome_heavy_page

import crawl.adapters.extract as extract_adapter
from crawl._internal.classifier import classify
from crawl.adapters.extract import TrafilaturaExtractPort
from crawl.schema import ExtractRecord

TOK = re.compile(r"\w+")


def _record(text: str) -> ExtractRecord:
    return ExtractRecord(title="t", text=text, markdown=text)


def _link_run_page() -> bytes:
    """A page whose visible text carries one long run of link labels."""
    return (
        "<html><head><title>Shop</title></head><body>"
        "<nav>"
        '<a href="/a">Home page main entry</a> '
        '<a href="/b">Shop catalog browse aisles</a> '
        '<a href="/c">Cart review checkout step</a>'
        "</nav>"
        "<main>"
        "<h1>Widget model premium product name</h1>"
        "<p>The widget description explains the premium materials used "
        "throughout the build and the care instructions for owners.</p>"
        "<ul>"
        + "".join(
            f"<li><a href='/x/{i}'>section label number {i}</a></li>"
            for i in range(8)
        )
        + "</ul>"
        "</main></body></html>"
    ).encode()


def test_block_link_density_counts_whole_anchor_spans() -> None:
    document = lxml_html.fromstring(_link_run_page().decode())
    spans: dict[int, set[tuple[str, ...]]] = {}
    for anchor in document.xpath("//a"):
        words = extract_adapter._CHROME_TOKENS.findall(
            " ".join(anchor.text_content().split()).casefold()
        )
        if words:
            spans.setdefault(len(words), set()).add(tuple(words))

    linked = [str(w).casefold() for w in "Home page main entry Shop catalog browse aisles".split()]
    mixed = linked + ["paragraph"]

    assert extract_adapter._block_link_density(linked, spans) == 1.0
    assert extract_adapter._block_link_density(mixed, spans) < 1.0


def test_trim_drops_a_link_dominated_block_and_adds_nothing() -> None:
    document = lxml_html.fromstring(_link_run_page().decode())
    link_run = " ".join(f"section label number {i}" for i in range(8))
    text = (
        "Widget model premium product name\n"
        "The widget description explains the premium materials used "
        "throughout the build and the care instructions for owners.\n"
        f"{link_run}"
    )
    before = Counter(TOK.findall(text.casefold()))

    trimmed = extract_adapter._trim_chrome_blocks(document, _record(text))
    after = Counter(TOK.findall(trimmed.text.casefold()))

    assert link_run not in trimmed.text
    assert trimmed.text != text
    assert len(trimmed.text) < len(text)
    assert not (after - before), "trim may never introduce a token"


def test_trim_keeps_blocks_shorter_than_the_min_block_words() -> None:
    document = lxml_html.fromstring(_link_run_page().decode())
    text = "Home page main entry\nCart review checkout step"

    trimmed = extract_adapter._trim_chrome_blocks(document, _record(text))

    assert trimmed.text == text


def test_trim_never_empties_the_extraction() -> None:
    document = lxml_html.fromstring(_link_run_page().decode())
    text = " ".join(f"section label number {i}" for i in range(8))

    trimmed = extract_adapter._trim_chrome_blocks(document, _record(text))

    # empty-vs-empty would score a spurious perfect F1 on an empty reference
    assert trimmed.text == text


def test_trim_keeps_blocks_below_the_link_density_floor() -> None:
    document = lxml_html.fromstring(_link_run_page().decode())
    text = (
        "Home page main entry and then a long prose sentence that explains "
        "why the materials matter to owners who read the page carefully."
    )

    trimmed = extract_adapter._trim_chrome_blocks(document, _record(text))

    assert trimmed.text == text


def test_extract_never_calls_the_trim_for_article_or_documentation(
    monkeypatch,
) -> None:
    body = _chrome_heavy_page()

    def explode(*_args, **_kwargs):  # noqa: ANN002, ANN003
        raise AssertionError("trim ran on a protected page type")

    monkeypatch.setattr(extract_adapter, "_trim_chrome_blocks", explode)
    port = TrafilaturaExtractPort()
    for url in (_ARTICLE_URL, _DOC_URL):
        assert classify(url)["page_type"] in extract_adapter._CATALOG_NON_LANE_TYPES
        port.extract(body, url)


def test_extract_runs_the_trim_after_the_lane_on_a_static_page(monkeypatch) -> None:
    body = _chrome_heavy_page()
    seen: list[str] = []
    original = extract_adapter._trim_chrome_blocks

    def spy(document, record):  # noqa: ANN001
        seen.append(record.text)
        return original(document, record)

    # Both gates open: the test proves the call site, not the thresholds.
    monkeypatch.setattr(extract_adapter, "_chrome_ratio", lambda *_a: 1.0)
    monkeypatch.setattr(extract_adapter, "_CATALOG_LEN_ALPHA", 0.0)
    monkeypatch.setattr(extract_adapter, "_TRIM_CHROME_RATIO", -1.0)
    monkeypatch.setattr(extract_adapter, "_trim_chrome_blocks", spy)

    TrafilaturaExtractPort().extract(body, _STATIC_URL)

    assert seen, "trim must run on the static lane after the guards"
