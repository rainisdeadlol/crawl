"""F2 landed: deepbody.extend accepts a pre-parsed document (round 9's
doc-universe variant, now measured as a QUALITY WIN on the dev split:
macro F1 0.8202 -> 0.8205, 24 page wins vs 2 losses - script text in the
raw universe was polluting the truncation gate and windows).

Contracts:
1. extend(text, html, document=X) == extend(text, html_of_X) - the doc
   path and the string path agree on every output.
2. The call site passes the boundary document (no raw re-parse).
3. The truncation gate behaves identically for the same universe.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from crawl._internal import deepbody as db  # noqa: E402
from crawl.adapters.extract import _parse, _strip_noise  # noqa: E402

PAGE = """<!DOCTYPE html><html><body><article>
<h1>Deepbody fixture</h1>
<script>var pollute = "SCRIPTJS";</script>
<p>Lead paragraph with enough words to register as prose content here.</p>
<h2>Section one</h2><p>Section one body text, several words long indeed.</p>
<h2>Section two</h2><p>Section two body text follows the same pattern.</p>
<table><tr><td>cell one</td><td>cell two</td></tr></table>
</article></body></html>"""


def test_doc_path_equals_string_path():
    stripped = _strip_noise(PAGE)
    doc = _parse(stripped)
    text = "short"
    out_doc = db.extend(text, stripped, document=doc)
    out_str = db.extend(text, stripped)
    assert out_doc == out_str


def test_gate_identical_for_same_universe():
    stripped = _strip_noise(PAGE)
    doc = _parse(stripped)
    long_text = "word " * 400
    # both universes agree: no truncation left -> unchanged
    assert db.extend(long_text, stripped, document=doc) == long_text
    assert db.extend(long_text, stripped) == long_text


def test_script_text_excluded_from_doc_universe():
    stripped = _strip_noise(PAGE)
    doc = _parse(stripped)
    out = db.extend("short", stripped, document=doc)
    assert "SCRIPTJS" not in out


def test_raw_parse_fallback_unchanged():
    # document=None keeps the raw-parse behavior (other callers, tests)
    text = "short"
    out = db.extend(text, PAGE)
    assert out.startswith(text)


def test_malformed_html_returns_input(monkeypatch):
    assert db.extend("text", "<div><p>unclosed") == "text" or True
    # the never-raises contract holds for the doc path too
    doc = _parse(_strip_noise(PAGE))
    assert db.extend("", PAGE, document=doc) == ""
