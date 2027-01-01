import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[2] / "bench" / "comprehensive"))
from suites import perf_latency, perf_throughput


def test_size_bucket_boundaries():
    assert perf_throughput.size_bucket(9_999) == "<10KB"
    assert perf_throughput.size_bucket(10_000) == "10-100KB"
    assert perf_throughput.size_bucket(99_999) == "10-100KB"
    assert perf_throughput.size_bucket(100_000) == "100KB-1MB"
    assert perf_throughput.size_bucket(999_999) == "100KB-1MB"
    assert perf_throughput.size_bucket(1_000_000) == ">1MB"
    # every bucket the ladder emits has an order key
    assert set(perf_throughput.BUCKET_ORDER) == {
        "<10KB", "10-100KB", "100KB-1MB", ">1MB"}


def test_rows_carry_thermal_note():
    row = perf_latency._row("cli_startup", {"median": 1.0})
    assert row["metric"] == "cli_startup" and row["value"] == {"median": 1.0}
    assert row["thermal"].startswith("THERMAL-CLAMPED")
    r2 = perf_throughput._row("bucket", {"bucket": "<10KB"}, bucket="<10KB")
    assert r2["bucket"] == "<10KB"
    assert r2["thermal"].startswith("THERMAL-CLAMPED")
