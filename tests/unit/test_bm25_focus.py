"""BM25 block focus scoring."""

from __future__ import annotations

import pytest

from crawl._internal.focus import focus

PAGE = "\n\n".join(
    [
        "Welcome to the almanac for first time growers.",
        "Cooking recipes for a weeknight dinner table.",
        "Vegetable harvest schedules for autumn fields.",
        "Travel routes across the northern coast roads.",
        "Pruning fruit trees in late winter months.",
    ]
)
VEG_BLOCK = "Vegetable harvest schedules for autumn fields."
LINKS = [
    "https://example.com/travel/roads",
    "https://example.com/cooking/dinner",
    "https://example.com/vegetable/harvest",
    "https://example.com/gardening/soil",
]


def test_focus_keeps_only_query_relevant_blocks_in_page_order():
    focused, _ = focus(PAGE, [], "vegetable harvest")
    assert focused.split("\n\n") == [VEG_BLOCK]


def test_focus_keeps_blocks_above_half_the_best_score_in_order():
    # Two matching blocks: the weaker one is above the 0.5 x best threshold
    # and stays, in its original position relative to the stronger one.
    text = "\n\n".join(
        [
            "Harvest notes for small vegetable plots.",
            "Unrelated block about city transit fares.",
            "Harvest calendar for vegetable fields with more harvest detail.",
        ]
    )
    focused, _ = focus(text, [], "vegetable harvest")
    assert focused == "\n\n".join(
        [
            "Harvest notes for small vegetable plots.",
            "Harvest calendar for vegetable fields with more harvest detail.",
        ]
    )


def test_focus_links_are_ranked_by_the_query_term_set():
    _, ranked = focus(PAGE, LINKS, "vegetable harvest")
    assert ranked[0] == "https://example.com/vegetable/harvest"
    assert sorted(ranked) == sorted(LINKS)


def test_focus_keeps_a_kept_block_heading_and_page_title():
    text = "\n\n".join(
        [
            "# Seasonal Almanac",
            "Cooking recipes for a weeknight dinner table.",
            "## Growing Notes",
            "Vegetable harvest schedules for autumn fields.",
        ]
    )
    focused, _ = focus(text, [], "vegetable harvest")
    assert focused == "\n\n".join(
        ["# Seasonal Almanac", "## Growing Notes", VEG_BLOCK]
    )


def test_focus_without_a_query_returns_input_unchanged():
    for query in ("", "   "):
        text, ranked = focus(PAGE, LINKS, query)
        assert text == PAGE
        assert ranked == LINKS


@pytest.mark.parametrize("text", ["", "\n\n\n", "   \n\n\t   "])
def test_focus_on_empty_blocks_returns_input_unchanged(text):
    focused, ranked = focus(text, LINKS, "vegetable harvest")
    assert focused == text
    assert ranked == LINKS


def test_focus_when_no_block_matches_returns_input_unchanged():
    text, ranked = focus(PAGE, LINKS, "quantum chromodynamics")
    assert text == PAGE
    assert ranked == LINKS


def test_focus_matches_cjk_query_terms_by_character_pairs():
    text = "\n\n".join(
        [
            "城市交通路线与地铁票价说明。",
            "秋收时节蔬菜采收日期安排。",
            "公园开放时间与导览地图。",
        ]
    )
    focused, ranked = focus(text, ["https://example.com/traffic"], "蔬菜采收")
    assert focused == "秋收时节蔬菜采收日期安排。"
    assert ranked == ["https://example.com/traffic"]


def test_focus_bounds_long_input_instead_of_partially_scoring_it():
    long_page = "\n\n".join(
        f"Block number {i} about ordinary filler words. " + "padding words " * 20
        for i in range(100)
    )
    assert len(long_page) > 20_000
    assert long_page.count("\n\n") < 200
    text, ranked = focus(long_page, LINKS, "vegetable harvest")
    assert text == long_page
    assert ranked == LINKS

    many_blocks = "\n\n".join(f"block {i}" for i in range(250))
    assert len(many_blocks) <= 20_000
    text, ranked = focus(many_blocks, LINKS, "block")
    assert text == many_blocks
    assert ranked == LINKS
