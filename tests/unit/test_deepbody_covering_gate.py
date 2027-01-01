"""Deepbody windows are scaffolding on covering extractions.

Leave-one-out on the 114 contained over-ship rows (recall >= 0.95, primary at
least 1.5x the reference with 800 chars of slack) attributed 170,914 chars of
excess to deepbody against 3,392 reference tokens: the dominant surplus
surface. The pages that carry some prose but sit below recovery_mode's 0.5
coverage floor keep the full deepbody budget, and that budget is where the
excess lives, so the covering gate must take the tight cap on them while a
chrome page whose prose is nav-hidden keeps the full recovery budget.
"""
from __future__ import annotations

import crawl.adapters.extract as ex
from crawl.adapters.extract import TrafilaturaExtractPort

_SENTINEL = "DEEPWINDOWSENTINEL"
# Beyond the tight supplementary cap, so the sentinel survives only under a
# full recovery budget; with it, the gate and the cap are distinguishable.
_PADDING = "P" * 700
_FILLER = (
    "Ordinary body prose with enough words to make this section read like a "
    "real article paragraph for the reader today."
)


def _covering_page() -> str:
    # Substantial prose trafilatura carries whole, plus the h2 windows
    # deepbody would otherwise append.
    body = "".join(
        f"<h2>Section {i} heading words for the topic</h2>"
        f"<p>{_FILLER} Section {i} paragraph with ordinary prose words for the reader.</p>"
        for i in range(40)
    )
    return f"<html><head><title>Covering</title></head><body><article>{body}</article></body></html>"


def _chrome_page() -> str:
    # Every prose element lives inside nav, so prose_coverage is 0.0: this
    # primary carries none of the page's content and must keep its windows.
    links = "".join(f"<li>Item {i} navigation link</li>" for i in range(200))
    return (
        "<html><head><title>MegaNav</title></head><body>"
        f"<div class='masthead'>{'Brand tagline words ' * 50}</div>"
        f"<nav><ul>{links}</ul></nav>"
        f"<footer>Footer {'copyright text ' * 30}</footer>"
        "</body></html>"
    )


def _sentinel_spy(monkeypatch) -> list[int]:
    calls: list[int] = []

    def extend(text: str, html: str, document=None) -> str:
        calls.append(len(text))
        return f"{text}{_PADDING}{_SENTINEL}"

    monkeypatch.setattr(ex.deepbody, "extend", extend)
    return calls


def test_deepbody_windows_drop_when_primary_covers_the_region(monkeypatch) -> None:
    # Force the recovery branch so only the covering gate can take the tight
    # cap; the padded sentinel exceeds that cap, so it survives iff the gate
    # fails to fire.
    monkeypatch.setattr(ex, "recovery_mode", lambda document, text, **kwargs: True)
    calls = _sentinel_spy(monkeypatch)

    record = TrafilaturaExtractPort().extract(
        _covering_page().encode(), "https://test.example/cover"
    )

    assert calls, "deepbody must still be consulted on a small DOM"
    assert _SENTINEL not in record.text, (
        "a primary that carries the region's prose must not ship deepbody windows"
    )


def test_deepbody_windows_survive_when_primary_carries_no_prose(monkeypatch) -> None:
    calls = _sentinel_spy(monkeypatch)

    record = TrafilaturaExtractPort().extract(
        _chrome_page().encode(), "https://test.example/nav"
    )

    assert calls
    assert _SENTINEL in record.text, (
        "a primary carrying none of the page's prose must keep the recovery windows"
    )
