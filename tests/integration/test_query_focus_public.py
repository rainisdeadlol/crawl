"""The query-focus API the parent wires into payload shaping and cache hits.

focus() is install()-free: importing the module registers no hook and mutates
no global state. These tests run the exact wiring line the parent uses.
"""

from __future__ import annotations

import crawl
from crawl._internal.focus import focus

FULL_TEXT = "\n\n".join(
    [
        "Welcome to the almanac for first time growers.",
        "Cooking recipes for a weeknight dinner table.",
        "Vegetable harvest schedules for autumn fields.",
        "Travel routes across the northern coast roads.",
    ]
)
LINKS = [
    "https://example.com/travel/roads",
    "https://example.com/vegetable/harvest",
]
VEG_BLOCK = "Vegetable harvest schedules for autumn fields."
TRAVEL_BLOCK = "Travel routes across the northern coast roads."


def test_importing_focus_does_not_extend_the_public_surface():
    assert crawl.__all__ == ["crawl", "crawl_many", "crawl_frontier"]
    assert "focus" not in dir(crawl)


def test_shape_step_wiring_rewrites_text_and_links():
    payload = {"url": "https://example.com/almanac", "text": FULL_TEXT, "links": list(LINKS)}
    # The one-line wiring instruction shipped to the parent.
    payload["text"], payload["links"] = focus(
        payload.get("text") or "", payload.get("links") or [], "vegetable harvest"
    )
    assert payload["text"] == VEG_BLOCK
    assert payload["links"][0] == "https://example.com/vegetable/harvest"


def test_cached_hit_refocuses_with_the_callers_query():
    # The cache stores the unfocused union, so each caller's query re-focuses
    # it independently.
    cached = {"text": FULL_TEXT, "links": list(LINKS)}
    cached["text"] = focus(cached["text"], [], "travel routes")[0]
    assert cached["text"] == TRAVEL_BLOCK

    cached = {"text": FULL_TEXT, "links": list(LINKS)}
    cached["text"] = focus(cached["text"], [], "vegetable harvest")[0]
    assert cached["text"] == VEG_BLOCK
