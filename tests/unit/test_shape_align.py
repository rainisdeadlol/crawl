"""Wave-5 final-text shape alignment: collapse repeated regions.

A later run of at least two long sentences that repeats an earlier run
verbatim is a re-rendering and collapses. A lone repeat, a run under the
token floor, and non-HTML bodies are left byte-identical.
"""
from __future__ import annotations

import re
from collections import Counter

import crawl.adapters.extract as extract_adapter
from crawl.adapters.extract import TrafilaturaExtractPort
from crawl.schema import ExtractRecord

TOK = re.compile(r"\w+")

_BLOCK = (
    "Card one name premium widget model appears in this catalog listing today. "
    "Card one description explains the premium materials used throughout the "
    "build and the care instructions for every owner."
)


def _normalized(text: str) -> str:
    return " ".join(text.split())


def test_collapses_a_repeated_run_and_keeps_its_tokens() -> None:
    text = f"{_BLOCK} {_BLOCK}"
    before = Counter(TOK.findall(text.casefold()))
    collapsed = extract_adapter._collapse_repeated_regions(text)
    after = Counter(TOK.findall(collapsed.casefold()))

    assert collapsed.count("Card one name") == 1
    assert after <= before
    assert sum(after.values()) < sum(before.values())


def test_lone_repeat_between_other_content_survives() -> None:
    lead = "Alpha beta gamma delta epsilon zeta eta theta words here today."
    other = "A completely different sentence about unrelated material here."
    text = f"{lead} {other} {lead}"

    assert extract_adapter._collapse_repeated_regions(text) == text


def test_run_under_the_token_floor_survives() -> None:
    short = "Alpha beta gamma delta epsilon zeta."
    text = f"{short} {short}"

    assert extract_adapter._collapse_repeated_regions(text) == text


def test_empty_text_is_unchanged() -> None:
    assert extract_adapter._collapse_repeated_regions("") == ""


def test_public_seam_aligns_final_text(monkeypatch) -> None:
    record = ExtractRecord(title="t", text=f"{_BLOCK} {_BLOCK}", markdown="md")
    monkeypatch.setattr(
        TrafilaturaExtractPort, "_extract_base", lambda self, body, url: record
    )

    out = TrafilaturaExtractPort().extract(b"<html><body>x</body></html>", "https://e/x")

    assert out.text.count("Card one name") == 1
    assert out.markdown == "md"


def test_non_html_body_skips_shape_alignment(monkeypatch) -> None:
    duplicated = f"{_BLOCK} {_BLOCK}"
    record = ExtractRecord(title="t", text=duplicated, markdown=duplicated)
    monkeypatch.setattr(
        TrafilaturaExtractPort, "_extract_base", lambda self, body, url: record
    )

    out = TrafilaturaExtractPort().extract(b'{"payload": true}', "https://e/data")

    assert out.text == duplicated
