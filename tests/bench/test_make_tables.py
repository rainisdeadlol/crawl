import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[2] / "bench" / "comprehensive"))

import make_tables as mt


def _row_metric(v, n=100):
    return {"metric": "text_f1", "value": v, "pages": n, "dataset": "WCXB-dev",
            "subset": "overall"}


def test_row_shape_and_never_zero_for_unknown():
    r = mt.row_metric("x", None, None, None, "-", "UNKNOWN", "UNKNOWN")
    assert r["latest"] == "UNKNOWN" and r["diff"] == "UNKNOWN"
    assert "0" != r["latest"]          # unknown is never disguised as zero


def test_row_diff_and_rel():
    r = mt.row_metric("x", 0.8112, 0.8106, 1497, "WCXB-dev", "PASS", "high")
    assert r["diff"] == "+0.0006"
    assert r["rel"].startswith("+0.")


def test_scoreboard_table_shape():
    rows = [mt.row_metric("m", 1.0, 0.5, 10, "d", "PASS", "low")]
    md = mt.scoreboard_md(rows, "ts")
    header = [ln for ln in md.splitlines() if ln.startswith("| Metric |")]
    assert len(header) == 1
    body = [ln for ln in md.splitlines() if ln.startswith("| m |")]
    assert len(body) == 1
    assert len(body[0].split("|")) == len(header[0].split("|"))  # cell count matches
