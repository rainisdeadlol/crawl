import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[2] / "bench" / "comprehensive"))
import harness


def test_stats_never_bare_mean():
    s = harness.stats([1.0, 2.0, 3.0, 4.0, 100.0])
    assert s["n"] == 5
    assert s["median"] == 3.0          # outlier does not drag the median
    assert s["p95"] > s["median"]      # outlier shows up in the tail, not the center


def test_record_writes_json():
    import json
    p = harness.record("selftest", [{"m": "x", "v": 1}], {"sha": "test"})
    data = json.loads(p.read_text())
    assert data["suite"] == "selftest" and data["rows"][0]["v"] == 1
    p.unlink()  # self-test cleans its own raw file


def test_paired_requires_same_window_semantics():
    r = harness.paired_a_b([1.0, 2.0, 3.0], [0.5, 2.0, 4.0])
    assert r["n"] == 3 and r["delta_median"] == 0.0


def test_read_page_bytes_gunzips():
    import gzip
    raw = b"<html>gz-page</html>"
    gz = gzip.compress(raw)
    p = harness.RAW / "selftest-gz.html.gz"
    p.write_bytes(gz)
    assert harness.read_page_bytes(p) == raw
    p.unlink()
