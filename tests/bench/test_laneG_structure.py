"""Unit tests for the Lane G structure comparator (Stage 4.3).

Tests quality_structure.compare_html / compare_docx on INLINE fixtures: a
constructed ExtractRecord vs a small inline manifest entry. No subprocess, no
corpus, no crawl extraction — pure comparison logic.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bench" / "comprehensive" / "suites"))

import quality_structure  # noqa: E402

from crawl.schema import ExtractRecord  # noqa: E402


def _record(tables, blocks):
    return ExtractRecord(title="t", text="x", markdown="x", tables=tables, blocks=blocks)


def _heading(level, text):
    return {"kind": "heading", "level": level, "text": text}


def test_compare_html_perfect_match_on_inline_fixture():
    expected = {
        "headings": [[1, "Grand Title"], [2, "Methods"], [3, "Details"], [4, "Footnote"]],
        "tables": [[3, 4], [2, 2]],
    }
    record = _record(
        tables=[{"rows": [[f"c{r}{c}" for c in range(4)] for r in range(3)]},
                {"rows": [["a", "b"], ["c", "d"]]}],
        blocks=[_heading(1, "Grand Title"), _heading(2, "Methods"),
                _heading(3, "Details"), _heading(4, "Footnote")],
    )
    res = quality_structure.compare_html(expected, record)
    assert res["accuracy"] == 1.0
    assert res["tables_matched"] == 2 and res["tables_expected"] == 2
    assert res["headings_matched"] == 4 and res["headings_expected"] == 4


def test_compare_html_detects_mismatching_row_count():
    expected = {"headings": [[1, "T"]], "tables": [[3, 4]]}
    # 3 rows declared but only 2 present
    record = _record(tables=[{"rows": [["a", "b", "c", "d"], ["e", "f", "g", "h"]]}],
                     blocks=[_heading(1, "T")])
    res = quality_structure.compare_html(expected, record)
    assert res["tables_matched"] == 0
    assert res["accuracy"] == 0.5  # 1 of 2 expected items matched


def test_compare_html_detects_heading_level_mismatch():
    expected = {"headings": [[2, "Section"]], "tables": []}
    record = _record(tables=[], blocks=[_heading(3, "Section")])
    res = quality_structure.compare_html(expected, record)
    assert res["headings_matched"] == 0
    assert res["accuracy"] == 0.0


def test_compare_docx_perfect_and_partial():
    expected = {"paragraphs": ["Alpha one.", "Alpha two.", "Alpha three."]}
    record = ExtractRecord(title="t", text="Alpha one.\nAlpha two.\nAlpha three.",
                           markdown="x", tables=[], blocks=[])
    perfect = quality_structure.compare_docx(expected, record)
    assert perfect["paragraphs_matched"] == 3
    assert perfect["accuracy"] == 1.0
    import dataclasses
    partial = quality_structure.compare_docx(expected, dataclasses.replace(
        record, text="Alpha one.\nAlpha three."))
    assert partial["paragraphs_matched"] == 2
    assert partial["accuracy"] == 2 / 3
