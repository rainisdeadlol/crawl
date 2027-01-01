"""Shared harness for the comprehensive campaign. Every suite imports this."""
import json
import os
import statistics
import time
from datetime import UTC, datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
RAW = HERE / "RAW"
WCXB_HTML = Path.home() / "datasets" / "wcxb" / "dev" / "html"

def wcxb_pages(limit=None):
    """WCXB dev-split pages (html.gz). Dev only; the test split is sealed."""
    pages = sorted(WCXB_HTML.glob("*.html.gz"))
    return pages[:limit] if limit else pages

def read_page_bytes(path):
    """Read a page, transparently gunzipping .gz."""
    data = path.read_bytes()
    if path.suffix == ".gz":
        import gzip
        data = gzip.decompress(data)
    return data

def suite_dir(name: str) -> Path:
    d = RAW / name
    d.mkdir(parents=True, exist_ok=True)
    return d

def record(suite: str, rows: list[dict], meta: dict) -> Path:
    """Write one JSON result file and print a one-line summary."""
    payload = {
        "suite": suite,
        "ts": datetime.now(UTC).isoformat(),
        "meta": meta,          # python version, sha, thermal note, params
        "rows": rows,          # list of metric dicts
    }
    out = suite_dir(suite) / f"{datetime.now(UTC):%Y%m%d-%H%M%S}.json"
    out.write_text(json.dumps(payload, indent=2))
    print(f"RECORDED {suite}: {len(rows)} rows -> {out}")
    return out

def stats(xs: list[float]) -> dict:
    """Median, p90, p95, p99, mean, stdev, n. Never return a bare mean."""
    if not xs:
        return {"n": 0, "median": None, "p90": None, "p95": None,
                "p99": None, "mean": None, "stdev": 0.0}
    xs = sorted(xs)
    def pct(p): 
        i = (len(xs) - 1) * p / 100
        lo, hi = int(i), min(int(i) + 1, len(xs) - 1)
        return xs[lo] + (xs[hi] - xs[lo]) * (i - lo)
    return {"n": len(xs), "median": statistics.median(xs),
            "p90": pct(90), "p95": pct(95), "p99": pct(99),
            "mean": statistics.fmean(xs),
            "stdev": statistics.stdev(xs) if len(xs) > 1 else 0.0}

def paired_a_b(a: list[float], b: list[float]) -> dict:
    """Same-window paired comparison; returns per-pair deltas, not hopes."""
    n = min(len(a), len(b))
    d = [b[i] - a[i] for i in range(n)]
    return {"n": n, "delta_median": statistics.median(d),
            "delta_rel": statistics.median(d) / statistics.median(a[:n]) if n else None}
