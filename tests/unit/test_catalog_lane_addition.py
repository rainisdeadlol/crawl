"""Addition-rate guard on the catalog lane.

The lane may only adopt a strip+re-extract when it introduces at most
_CATALOG_ADDITION_MAX distinct token types per baseline token, alongside the
length floor. The chrome-heavy fixture comes from the wave-1 lane tests.

Since the junk-baseline exception (test_catalog_lane_junk_baseline.py), the
ceiling keeps full authority only for baselines that carry real content, so
the rejection test runs on a fixture whose extraction includes article prose.
"""
from __future__ import annotations

from test_catalog_lane import _STATIC_URL, _chrome_heavy_page

import crawl.adapters.extract as extract_adapter
from crawl.adapters.extract import TrafilaturaExtractPort

_BODY_SENTENCES = (
    "The harbor crane lifted a copper kettle onto the shipping manifest table. "
    "Nine lanterns burned along the pier while the tide pulled at the moorings. "
    "A mechanic tightened the flywheel, then measured the gap with a brass gauge. "
    "Warehouse ledgers recorded every bolt that left the loading yard. "
    "Inspectors signed off each crate before the freight train arrived. "
    "The night shift repacked the pallets and locked the yard gate."
)


def _chrome_heavy_page_with_body() -> bytes:
    """The card page plus enough article prose that the baseline extraction
    carries content: chrome ratio under the junk-baseline floor."""
    html = _chrome_heavy_page().decode()
    article = f"<article><p>{_BODY_SENTENCES * 4}</p></article>"
    return html.replace("<footer>", f"{article}<footer>").encode()


def test_addition_rate_counts_distinct_new_types_over_baseline_tokens() -> None:
    baseline = "the cat sat on the mat"  # 6 tokens
    reextract = baseline + " and a dog"  # 3 token types the baseline lacks

    assert extract_adapter._addition_rate(baseline, reextract) == 0.5


def test_addition_rate_is_case_insensitive_and_handles_empty_input() -> None:
    assert extract_adapter._addition_rate("The Cat SAT", "the cat sat") == 0.0
    assert extract_adapter._addition_rate("", "anything at all") == 0.0
    assert extract_adapter._addition_rate("a " * 10, "a " * 10 + "b") == 0.1


def test_body_fixture_baseline_is_not_junk() -> None:
    body = _chrome_heavy_page_with_body()
    port = TrafilaturaExtractPort()
    document = extract_adapter._parse(extract_adapter._strip_noise(body.decode()))
    record = port._extract_once(body, _STATIC_URL)
    if isinstance(record, tuple):
        record = record[0]

    chrome = extract_adapter._chrome_text(document)
    assert document is not None
    ratio = extract_adapter._chrome_ratio(document, record.text, chrome)
    assert ratio < extract_adapter._CATALOG_JUNK_BASELINE_CHROME, (
        "the rejection fixture's baseline must carry content, or the "
        "junk-baseline exception would adopt the swap and this file's "
        "ceiling test would be vacuous"
    )


def test_catalog_lane_rejects_a_swap_over_the_addition_ceiling(monkeypatch) -> None:
    body = _chrome_heavy_page_with_body()
    port = TrafilaturaExtractPort()
    # Open the length floor so only the addition ceiling can block the swap,
    # and close the ceiling completely (-1.0 rejects every rate).
    monkeypatch.setattr(extract_adapter, "_CATALOG_LEN_ALPHA", 0.0)
    monkeypatch.setattr(extract_adapter, "_CATALOG_ADDITION_MAX", -1.0)
    # The baseline carries content (chrome ratio under the junk floor, proven
    # above), so the junk-baseline exception must not rescue the swap.
    record = port._extract_once(body, _STATIC_URL)
    if isinstance(record, tuple):
        record = record[0]

    out = port._catalog_lane_swap(body.decode(), record, _STATIC_URL)
    assert out is record, "ceiling must keep rejecting swaps over a content baseline"
