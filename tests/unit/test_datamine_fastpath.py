"""Datamine fast-path pins: forbidden-char rejects must hold on raw input.

The fast path checks character classes BEFORE the whitespace-collapse
regex sub. These pins make that equivalence explicit: collapse never
removes non-whitespace characters, so a reject on raw is a reject on the
collapsed text, and accepts keep their collapsed form.
"""
from __future__ import annotations

from crawl._internal.datamine import _prose, _scalar


def test_scalar_rejects_forbidden_chars_before_collapse():
    assert _scalar("  bad=value ") is None
    assert _scalar("path/to/thing") is None
    assert _scalar("a{b}") is None


def test_scalar_still_accepts_whitespace_padded_names():
    assert _scalar("  Ada Lovelace ") == "Ada Lovelace"
    assert _scalar("Tesla\tModel 3") == "Tesla Model 3"


def test_prose_rejects_forbidden_chars_before_collapse():
    assert _prose("  bad <template> value with many real words here ") is None
    assert _prose("equals = sign inside a longer sentence with words") is None


def test_prose_still_accepts_whitespace_padded_prose():
    text = _prose("  The quick brown fox jumps over the lazy dog again ")
    assert text == "The quick brown fox jumps over the lazy dog again"
