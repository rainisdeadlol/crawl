"""Addition-rate guard on the catalog lane.

The lane may only adopt a strip+re-extract when it introduces at most
_CATALOG_ADDITION_MAX distinct token types per baseline token, alongside the
length floor. The chrome-heavy fixture comes from the wave-1 lane tests.
"""
from __future__ import annotations

from test_catalog_lane import _STATIC_URL, _chrome_heavy_page

import crawl.adapters.extract as extract_adapter
from crawl.adapters.extract import TrafilaturaExtractPort


def test_addition_rate_counts_distinct_new_types_over_baseline_tokens() -> None:
    baseline = "the cat sat on the mat"  # 6 tokens
    reextract = baseline + " and a dog"  # 3 token types the baseline lacks

    assert extract_adapter._addition_rate(baseline, reextract) == 0.5


def test_addition_rate_is_case_insensitive_and_handles_empty_input() -> None:
    assert extract_adapter._addition_rate("The Cat SAT", "the cat sat") == 0.0
    assert extract_adapter._addition_rate("", "anything at all") == 0.0
    assert extract_adapter._addition_rate("a " * 10, "a " * 10 + "b") == 0.1


def test_catalog_lane_rejects_a_swap_over_the_addition_ceiling(monkeypatch) -> None:
    body = _chrome_heavy_page()
    port = TrafilaturaExtractPort()
    # Open the length floor so only the addition ceiling can block the swap.
    monkeypatch.setattr(extract_adapter, "_CATALOG_LEN_ALPHA", 0.0)
    monkeypatch.setattr(extract_adapter, "_CATALOG_ADDITION_MAX", -1.0)

    assert port.extract(body, _STATIC_URL) == port._extract_once(body, _STATIC_URL)
