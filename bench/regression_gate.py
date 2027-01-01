"""Performance regression gate over the war-room track history.

Reads ``bench/results/history.jsonl`` (one JSON row per war-room run), takes
the newest sha as CURRENT and every other sha as BASELINE, and flags a
regression only when ALL of the following hold:

- the current and baseline arms ran the SAME extraction environment
  (extract_module + rs_active): a different environment refuses the
  comparison instead of producing a fake verdict;
- the current warm-median is >25% above the baseline median AND the delta
  exceeds 3x the baseline's own stdev (noise guard - the box drifts);
- every compared row has zero digest drift: drifted rows are a QUALITY break
  and are reported separately, never averaged into a perf verdict.

Exit codes: 0 = no regression (or comparison refused), 1 = REGRESSION,
2 = insufficient data. Designed as a non-blocking CI warning job: the
history file is local-first, so CI runs it only when the file exists.

    .venv/bin/python bench/regression_gate.py [--history bench/results/history.jsonl]
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

REGRESSION_THRESHOLD = 0.25
STDEV_GUARD = 3.0
MIN_BASELINE_ROWS = 3


def _load(history: Path) -> list[dict]:
    rows: list[dict] = []
    if not history.exists():
        return rows
    for line in history.read_text().splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if row.get("warm_median_ms") is None:
            continue
        rows.append(row)
    rows.sort(key=lambda r: r.get("ts") or "")
    return rows


def _env(row: dict) -> tuple:
    return (row.get("extract_module"), bool(row.get("rs_active")))


def evaluate(rows: list[dict]) -> tuple[int, str]:
    if len(rows) < MIN_BASELINE_ROWS + 1:
        return 2, f"insufficient data: {len(rows)} rows"
    current_sha = rows[-1]["sha"]
    current_all = [r for r in rows if r["sha"] == current_sha]
    baseline_all = [r for r in rows if r["sha"] != current_sha]
    if not baseline_all:
        return 2, "insufficient data: no baseline rows"

    current_env = _env(current_all[-1])
    baseline = [r for r in baseline_all if _env(r) == current_env]
    if len(baseline) < MIN_BASELINE_ROWS:
        return 0, (
            f"comparison REFUSED: current environment {current_env} has "
            f"{len(baseline)} matching baseline rows; a different extraction "
            "environment must never produce a perf verdict"
        )

    # digest drift is a quality break: excluded from the perf arms, reported
    current_clean = [r for r in current_all if not r.get("digest_drift_pages")]
    baseline_clean = [r for r in baseline if not r.get("digest_drift_pages")]
    drift_rows = len(current_all) - len(current_clean)
    if len(current_clean) < 1 or len(baseline_clean) < MIN_BASELINE_ROWS:
        return 2, "insufficient clean (zero-drift) rows to compare"

    current_median = statistics.median(r["warm_median_ms"] for r in current_clean)
    baseline_median = statistics.median(
        r["warm_median_ms"] for r in baseline_clean
    )
    baseline_stdev = statistics.median(
        r.get("warm_stdev_ms") or 0.0 for r in baseline_clean
    )
    delta = current_median - baseline_median
    delta_pct = delta / baseline_median * 100 if baseline_median else 0.0

    lines = [
        f"current {current_sha[:12]}: {current_median:.2f} ms "
        f"(n={len(current_clean)} rows)",
        f"baseline: {baseline_median:.2f} ms (n={len(baseline_clean)} rows, "
        f"stdev {baseline_stdev:.2f})",
        f"delta: {delta:+.2f} ms ({delta_pct:+.1f}%)",
    ]
    if drift_rows:
        lines.append(
            f"WARNING: {drift_rows} current row(s) carry digest drift - a "
            "quality break, reported separately and excluded from this verdict"
        )
    is_regression = (
        delta > 0
        and delta_pct / 100 > REGRESSION_THRESHOLD
        and delta > STDEV_GUARD * baseline_stdev
    )
    if is_regression:
        lines.append(
            f"REGRESSION: warm median {delta_pct:+.1f}% vs baseline "
            f"(>25% and >{STDEV_GUARD}x stdev, zero digest drift in arms)"
        )
        return 1, "\n".join(lines)
    lines.append("OK: no regression (thresholds: >25% and >3x baseline stdev)")
    return 0, "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--history", default="bench/results/history.jsonl",
        help="war-room track history (JSONL)",
    )
    args = parser.parse_args(argv)
    rows = _load(Path(args.history))
    if not rows:
        print("no history rows; nothing to gate (exit 0 so a missing local "
              "file never blocks CI)")
        return 0
    code, report = evaluate(rows)
    print(report)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
