"""scripts/validate_results.py: the completion gate must not pass a shell page.

Challenger r1 F7: a title-only row (a JS shell has a title and nothing
extractable) passed the validator, so SKILL.md's completion criteria could be
met by a broken crawl.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import validate_results as vr


def _row(fields):
    return json.dumps({"url": "http://example.com/x", "status": "ok",
                       "fields": fields, "errors": []})


def test_title_only_row_fails():
    # A JS shell carries a title; that is not extracted content.
    assert vr.check(_row({"title": "Just a moment...", "text": "",
                          "markdown": "", "tables": []}), "l1") is not None


def test_text_row_passes():
    assert vr.check(_row({"title": "T", "text": "real content",
                          "markdown": "real content", "tables": []}), "l1") is None


def test_structured_row_passes():
    assert vr.check(_row({"title": "T", "tables": [["a", "b"]]}), "l1") is None
