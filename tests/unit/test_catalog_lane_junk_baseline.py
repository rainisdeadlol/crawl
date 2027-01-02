"""Junk-baseline exception on the catalog lane swap.

WCXB 3067/3068/2922/0113 class: the primary ships a chrome-dominated pick
(Steam footer, CSS-class soup). The strip+re-extract recovers the real body,
but the addition rate against the junk baseline is meaningless: the baseline
holds a handful of token occurrences, so any real recovery 'invents
vocabulary' at 2-8.5x the ceiling and was rejected. Measured on the four
pages: the swap is strictly less chrome than the junk baseline and covers no
less page prose, while the one intended rejection (WCXB 4495) covers less.

Rule: when the addition ceiling fires, the swap may still be adopted iff the
baseline is itself junk (chrome >= _CATALOG_JUNK_BASELINE_CHROME), the swap is
strictly less chrome than the baseline, and the swap covers at least as much
page prose. The ceiling keeps full authority for normal baselines.
"""
from __future__ import annotations

from dataclasses import replace

from test_catalog_lane import _STATIC_URL, _chrome_heavy_page

from crawl.adapters.extract import ExtractRecord, TrafilaturaExtractPort

_BASE_CHROME = "category section 3 department label "  # nav tokens
_CARD_TEXT = (
    "widget model 0 premium product name price 0 dollars rating 0 "
    "widget model 1 premium product name price 1 dollars rating 1 "
    "widget model 2 premium product name price 2 dollars rating 2"
)
_MIXED_BASELINE = (
    "category section 3 department label widget model 0 premium product "
    "name price 0 dollars rating 0 ship returns support"
)


def _swap_port(monkeypatch, swapped_text: str) -> TrafilaturaExtractPort:
    """A port whose strip+re-extract yields swapped_text verbatim."""
    port = TrafilaturaExtractPort()
    monkeypatch.setattr(
        port, "_extract_once_context", lambda body, url, **kw: (
            replace(ExtractRecord(), text=swapped_text), None, ""
        )
    )
    return port


def _lane_record(text: str) -> ExtractRecord:
    return replace(ExtractRecord(), text=text)


def test_lane_adopts_recovery_over_a_junk_baseline(monkeypatch) -> None:
    # The ceiling fires (a 4-token junk baseline rates any recovery over 0.10)
    # and the junk-baseline exception adopts the swap: less chrome, no less
    # prose coverage. Red before the fix: the junk shipped instead.
    body = _chrome_heavy_page()
    port = _swap_port(monkeypatch, _CARD_TEXT)
    record = _lane_record(_BASE_CHROME * 3)

    out = port._catalog_lane_swap(body.decode(), record, _STATIC_URL)
    assert out.text == _CARD_TEXT, "recovery must be adopted over the junk baseline"


def test_lane_keeps_ceiling_authority_on_a_normal_baseline(monkeypatch) -> None:
    # A baseline that carries real content (chrome ratio under the junk floor)
    # is not junk: the addition ceiling rejects the inventing swap as before.
    body = _chrome_heavy_page()
    port = _swap_port(monkeypatch, "link 5 link 12 link 13 ship returns support")
    record = _lane_record(_MIXED_BASELINE)

    out = port._catalog_lane_swap(body.decode(), record, _STATIC_URL)
    assert out.text == _MIXED_BASELINE, "ceiling must keep rejecting inventing swaps"


def test_lane_rejects_a_junk_baseline_swap_that_is_not_less_chrome(monkeypatch) -> None:
    # The exception needs the swap to move toward content. A swap that is as
    # chrome-heavy as the junk baseline (WCXB 4495 shape) stays rejected.
    body = _chrome_heavy_page()
    port = _swap_port(monkeypatch, "link 0 link 1 link 2 department label category")
    record = _lane_record(_BASE_CHROME * 3)

    out = port._catalog_lane_swap(body.decode(), record, _STATIC_URL)
    assert out.text == record.text, "chrome-heavy swap over a junk baseline stays rejected"
