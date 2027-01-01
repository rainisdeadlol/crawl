import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[2] / "bench" / "comprehensive"))

from suites.competitors import summarize


def _samples(chars_list, err=""):
    return [{"ms": 10.0 + i, "chars": c, "err": err} for i, c in enumerate(chars_list)]


def test_summarize_success_rate_and_pending_f1():
    per = {"crawl": _samples([100, 0, 200]), "empty": []}
    out = summarize(per)
    assert out["crawl"]["success_rate"] == round(2 / 3, 3)
    assert out["crawl"]["f1"] == "needs-WCXB-comparator"   # pending, never zero
    assert out["crawl"]["latency"]["n"] == 3
    assert out["empty"]["success_rate"] == 0.0


def test_summarize_counts_errors_as_failures():
    per = {"x": _samples([100, 0], err="ParseError")}
    out = summarize(per)
    assert out["x"]["success_rate"] == 0.0
