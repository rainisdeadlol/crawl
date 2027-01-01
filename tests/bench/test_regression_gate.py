"""F-final regression gate (bench/regression_gate.py).

Contracts:
1. Warm-median regression >25% at the same sha-family with 0 digest drift
   and enough samples -> exit 1 (regression).
2. A healthy current sha -> exit 0.
3. Rows from incompatible environments (different extract_module or rs_active)
   are refused as a comparison basis -> exit 0 with a refusal note, never a
   regression verdict built on incompatible arms.
4. Fewer than 3 baseline rows -> exit 2 (insufficient data), never a verdict.
5. Rows with digest drift are excluded from the perf comparison (drift is a
   quality break, reported separately, never averaged into a perf verdict).
6. The stdev guard: a delta inside 3x the baseline stdev is noise, not a
   regression, even when it exceeds 25%.
"""
import json
import subprocess
import sys
from pathlib import Path

GATE = Path(__file__).resolve().parents[2] / "bench" / "regression_gate.py"


def _row(sha, median, module="trafilatura_rs._core", rs=True, drift=0,
         stdev=0.2, ts="2026-12-26T12:00:00"):
    return {
        "sha": sha, "ts": ts, "pages": 20, "reps": 3,
        "warm_median_ms": median, "warm_stdev_ms": stdev,
        "extract_module": module, "rs_active": rs,
        "digests": {"a": "1"}, "record_digests": {"a": "2"},
        "digest_drift_pages": drift, "same_sha": False,
    }


def _write_history(tmp_path, rows):
    history = tmp_path / "history.jsonl"
    with open(history, "w") as fh:
        for row in rows:
            fh.write(json.dumps(row) + "\n")
    return history


def _run(history: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(GATE), "--history", str(history)],
        capture_output=True, text=True, timeout=60,
    )


def test_healthy_current_sha_exits_zero(tmp_path):
    rows = [_row("aaa1", 12.0), _row("aaa1", 12.2), _row("aaa1", 11.9),
            _row("bbb2", 12.1), _row("bbb2", 12.0), _row("bbb2", 12.3)]
    result = _run(_write_history(tmp_path, rows))
    assert result.returncode == 0, result.stdout + result.stderr


def test_regression_over_25_percent_exits_one(tmp_path):
    rows = [_row("aaa1", 10.0), _row("aaa1", 10.1), _row("aaa1", 10.0),
            _row("bbb2", 14.0), _row("bbb2", 14.1), _row("bbb2", 14.0)]
    result = _run(_write_history(tmp_path, rows))
    assert result.returncode == 1, result.stdout + result.stderr
    assert "REGRESSION" in result.stdout


def test_incompatible_environment_refuses_comparison(tmp_path):
    rows = [_row("aaa1", 10.0, module="trafilatura.extract"),
            _row("aaa1", 10.1, module="trafilatura.extract"),
            _row("aaa1", 10.0, module="trafilatura.extract"),
            _row("bbb2", 14.0, module="trafilatura_rs._core"),
            _row("bbb2", 14.1, module="trafilatura_rs._core")]
    result = _run(_write_history(tmp_path, rows))
    assert result.returncode == 0, result.stdout
    assert "refused" in result.stdout.lower()


def test_insufficient_baseline_exits_two(tmp_path):
    rows = [_row("aaa1", 10.0), _row("aaa1", 14.0)]
    result = _run(_write_history(tmp_path, rows))
    assert result.returncode == 2, result.stdout


def test_drift_rows_excluded_from_perf_comparison(tmp_path):
    rows = [_row("aaa1", 10.0), _row("aaa1", 10.1), _row("aaa1", 10.0),
            _row("bbb2", 10.2, drift=0), _row("bbb2", 10.1, drift=3)]
    result = _run(_write_history(tmp_path, rows))
    # the drifted row must not drag the current median to a false regression
    assert result.returncode == 0, result.stdout


def test_stdev_guard_noise_not_regression(tmp_path):
    # 30% median delta but a huge baseline stdev: noise, not a regression
    rows = [_row("aaa1", 10.0, stdev=2.0), _row("aaa1", 10.1, stdev=2.0),
            _row("aaa1", 10.0, stdev=2.0),
            _row("bbb2", 13.5, stdev=2.0), _row("bbb2", 13.4, stdev=2.0)]
    result = _run(_write_history(tmp_path, rows))
    assert result.returncode == 0, result.stdout


def test_drift_reported_separately(tmp_path):
    rows = [_row("aaa1", 10.0), _row("aaa1", 10.1), _row("aaa1", 10.0),
            _row("bbb2", 10.2, drift=0), _row("bbb2", 10.2, drift=0),
            _row("bbb2", 10.2, drift=3)]
    result = _run(_write_history(tmp_path, rows))
    assert result.returncode == 0
    assert "drift" in result.stdout.lower()
    assert "excluded" in result.stdout.lower()
