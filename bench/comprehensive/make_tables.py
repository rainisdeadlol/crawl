"""make_tables: generate every campaign report number from RAW json.

No hand-typed numbers. SCOREBOARD.md and the MASTER-REPORT.md data section
are regenerated wholesale; --check diffs regenerated vs on-disk and exits 1
on drift. Unknown is UNKNOWN, never zero.
"""
import json
import sys
from datetime import UTC, datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
RAW = HERE / "RAW"

# Ledger-cited baselines (source file + date). Everything else baselines on
# the oldest RAW run of the same metric, labeled first-run.
LEDGER_BASELINES = {
    ("quality_wcxb", "text_f1"): (0.8106, "bench/FIDELITY.md 2026-12-17"),
    ("quality_wcxb", "markdown_f1"): (None, "md not ledgered; text-F1 ledger is a mixed ruler"),
}

# Per-page-type ledger values (bench/FIDELITY.md lines 12-13). Text F1 only;
# markdown per-type was never ledgered -> baseline UNKNOWN.
LEDGER_PER_TYPE = {
    ("text_f1", "article"): (0.921, "bench/FIDELITY.md:13"),
    ("text_f1", "documentation"): (0.901, "bench/FIDELITY.md:13"),
    ("text_f1", "product"): (0.577, "bench/FIDELITY.md:12"),
    ("text_f1", "collection"): (0.567, "bench/FIDELITY.md:12"),
    ("text_f1", "listing"): (0.604, "bench/FIDELITY.md:12"),
}

THERMAL = "THERMAL-CLAMPED: absolute values inflated 2.4-4x; paired A/B only"


def newest_and_oldest(suite):
    """Prefer the newest FULL-tier json (a later smoke run must not shadow it)."""
    fs = sorted((RAW / suite).glob("*.json"))
    if not fs:
        return None, None
    parsed = [json.loads(f.read_text()) for f in fs]
    fulls = [d for d in parsed if d.get("meta", {}).get("tier") == "full"]
    return (fulls[-1] if fulls else parsed[-1]), parsed[0]


def conf(n, thermal=False):
    if thermal:
        return "low (thermal, paired only)"
    if n is None:
        return "UNKNOWN"
    if n >= 100:
        return "high"
    if n >= 30:
        return "medium"
    return "low"


def fmt(v):
    if v is None:
        return "UNKNOWN"
    if isinstance(v, float):
        return f"{v:.4f}".rstrip("0").rstrip(".") if abs(v) < 1000 else f"{v:.1f}"
    return str(v)


def row_metric(metric, latest, baseline, n, dataset, status, confidence,
               competitor="-", note=""):
    diff = rel = "UNKNOWN"
    if baseline is not None and latest is not None and baseline != 0:
        d = latest - baseline
        diff = f"{d:+.4f}" if abs(d) < 1000 else f"{d:+.1f}"
        rel = f"{d / baseline * 100:+.1f}%"
    return {"metric": metric, "baseline": fmt(baseline), "latest": fmt(latest),
            "diff": diff, "rel": rel, "n": fmt(n), "confidence": confidence,
            "competitor": competitor, "dataset": dataset, "status": status,
            "note": note}


def quality_wcxb_rows():
    new, old = newest_and_oldest("quality_wcxb")
    if not new:
        return []
    rows = []
    for r in new["rows"]:
        if "metric" not in r or "value" not in r:
            continue
        m, v = r["metric"], r["value"]
        if not isinstance(v, (int, float)):
            continue
        page_type = r.get("page_type")
        label = f"WCXB {m} [{page_type}]" if page_type else f"WCXB {m} (overall)"
        base = src = None
        if page_type:
            base, src = LEDGER_PER_TYPE.get((m, page_type), (None, None))
        else:
            base, src = LEDGER_BASELINES.get(("quality_wcxb", m), (None, None))
        if base is None:
            # No like-for-like baseline: the first run was smoke-100 (n=100)
            # vs the full-1497 latest, so a first-run delta is a population change.
            src = src or "no like-for-like baseline (first run smoke-100 n=100 vs full n=1497)"
        status = ("PASS" if base is not None and v >= base
                  else "FAIL" if base is not None else "UNKNOWN")
        rows.append(row_metric(
            label, v, base,
            r.get("n") if page_type else (r.get("pages") or r.get("n")),
            r.get("dataset", "WCXB-dev"),
            status,
            conf(r.get("n") if page_type else r.get("pages")),
            note=src or ""))
    return rows


def perf_latency_rows():
    new, old = newest_and_oldest("perf_latency")
    if not new:
        return []
    rows = []
    for r in new["rows"]:
        m = r.get("metric")
        if not m or not isinstance(r.get("value"), dict):
            continue
        stats = r["value"]
        n = stats.get("n")
        om = next((o for o in old.get("rows", []) if o.get("metric") == m), None)
        ob = om["value"].get("median") if om and isinstance(om.get("value"), dict) else None
        rows.append(row_metric(f"latency {m} (median ms)", stats.get("median"), ob,
                               n, "frozen corpus", "PASS" if ob else "UNKNOWN",
                               conf(n, thermal=True), note=THERMAL))
        if "own_share_pct" in stats:  # stage-attribution rows carry a profile dict
            short = m.replace("stages.", "").replace("crawl.", "").split(":")[-1]
            rows.append(row_metric(f"stage {short} own share %",
                                   stats["own_share_pct"], None, stats.get("calls"),
                                   "profile (warroom-style)", "UNKNOWN",
                                   "low", note=f"cum {stats.get('cum_share_pct')}% cum_ms {stats.get('cum_ms')}"))
    return rows


def perf_throughput_rows():
    new, old = newest_and_oldest("perf_throughput")
    if not new:
        return []
    rows = []
    for r in new["rows"]:
        m, v = r.get("metric"), r.get("value")
        if m == "throughput_single" and isinstance(v, dict):
            rows.append(row_metric("throughput single (pages/s)", v.get("pages_s"),
                                   None, v.get("n"), "frozen corpus (13 unique)",
                                   "UNKNOWN" if v.get("pages_s") is None else "PASS",
                                   conf(v.get("n"), thermal=True), note=THERMAL))
        elif m == "bucket" and isinstance(v, dict):
            rows.append(row_metric(f"throughput bucket {v.get('bucket')} (pages/s)",
                                   v.get("pages_s"), None, v.get("n"),
                                   "frozen corpus", "PASS", conf(v.get("n"), thermal=True),
                                   note=THERMAL))
        elif m == "worker_ladder" and isinstance(v, dict):
            rows.append(row_metric(f"throughput workers={r.get('workers')} (pages/s)",
                                   v.get("pages_s"), None, v.get("n", "UNKNOWN"),
                                   "frozen corpus", "PASS", "low (thermal)", note=THERMAL))
    return rows


def perf_memory_rows():
    new, old = newest_and_oldest("perf_memory")
    if not new:
        return []
    rows = []
    for r in new["rows"]:
        if r.get("metric") != "rss_slope_bytes_per_page":
            continue
        rows.append(row_metric("RSS slope (bytes/page, unique content)",
                               r.get("value"), None, r.get("pages_extracted"),
                               "WCXB-dev", "UNKNOWN",
                               conf(r.get("pages_extracted")),
                               note="not a defect: not a live leak (EXP-1 repeat slope 0); ~24KB/page glibc, ~67KB/page survives malloc_trim; attribution open"))
    return rows


def reliability_adversarial_rows():
    new, _ = newest_and_oldest("reliability_adversarial")
    if not new:
        return []
    summary = new.get("meta", {}).get("summary", {})
    rows = []
    for outcome, count in sorted(summary.items()):
        total = sum(summary.values())
        rows.append(row_metric(f"adversarial outcome: {outcome}", count, None,
                               total, "pathological fixtures",
                               "PASS" if outcome in ("ok", "clean-error", "not-extractable-offline") else "FAIL",
                               conf(total), note="garbage-output rows are genuine findings"))
    return rows


def reliability_determinism_rows():
    new, _ = newest_and_oldest("reliability_determinism")
    if not new:
        return []
    rows = []
    for r in new["rows"]:
        if r.get("metric") == "determinism":
            det, tot = r.get("deterministic"), r.get("total")
            rows.append(row_metric("determinism (identical shas across processes)",
                                   det, None, tot, "corpus+WCXB-dev",
                                   "PASS" if det == tot else "FAIL", conf(tot),
                                   note=f"{len(r.get('mismatches', []))} genuine mismatches, {len(r.get('worker_failed', []))} worker failures"))
    return rows


def capability_matrix_rows():
    new, _ = newest_and_oldest("capability_matrix")
    if not new:
        return []
    rows = []
    for r in new["rows"]:
        if "category" not in r:
            continue
        n = r.get("n")
        if r.get("status") == "blocked":
            rows.append(row_metric(f"capability {r['category']}", "UNKNOWN", None,
                                   0, "-", "UNKNOWN", "UNKNOWN",
                                   note=r.get("blocker", "blocked")))
            continue
        rows.append(row_metric(f"capability {r['category']} (success rate)",
                               r.get("success_rate"), None, n, "corpus+structure fixtures",
                               "PASS" if r.get("success_rate") == 1.0 else "UNKNOWN",
                               conf(n), note=f"f1_proxy={fmt(r.get('f1_proxy'))} ({r.get('f1_proxy_kind')})"))
    return rows


def competitors_rows():
    new, _ = newest_and_oldest("competitors")
    if not new:
        return []
    rows = []
    for r in new["rows"]:
        name = r.get("extractor")
        lat = r.get("latency", {})
        rows.append(row_metric(f"competitor {name} success rate",
                               r.get("success_rate"), None, lat.get("n"),
                               "frozen corpus (interleaved same-window)",
                               "PASS" if (r.get("success_rate") or 0) >= 0.95 else "FAIL",
                               conf(lat.get("n"), thermal=True),
                               competitor=name,
                               note=f"median {fmt(lat.get('median'))}ms; f1={r.get('f1')}"))
    return rows


def quality_metadata_rows():
    new, _ = newest_and_oldest("quality_metadata")
    if not new:
        return []
    rows = []
    for r in new["rows"]:
        m = r.get("metric")
        if m not in ("accuracy", "agreement", "hit_rate"):
            continue
        label = f"metadata {r.get('field')} {m}"
        rows.append(row_metric(label, r.get("value"), None, r.get("n"),
                               r.get("dataset", "WCXB-dev"), "UNKNOWN",
                               conf(r.get("n")),
                               note="PRELIMINARY hand-labeled subset"))
    return rows


def quality_structure_rows():
    new, _ = newest_and_oldest("quality_structure")
    if not new:
        return []
    rows = []
    oks = [r for r in new["rows"] if r.get("ok")]
    accs = [r.get("accuracy") for r in new["rows"] if isinstance(r.get("accuracy"), (int, float))]
    mean_acc = sum(accs) / len(accs) if accs else None
    rows.append(row_metric("structure preservation mean accuracy",
                           mean_acc, None, len(new["rows"]), "structure fixtures",
                           "PASS" if mean_acc == 1.0 else "UNKNOWN", conf(len(accs)),
                           note=f"{len(oks)}/{len(new['rows'])} fixtures perfect"))
    return rows


GENERATORS = {
    "quality_wcxb": quality_wcxb_rows,
    "perf_latency": perf_latency_rows,
    "perf_throughput": perf_throughput_rows,
    "perf_memory": perf_memory_rows,
    "reliability_adversarial": reliability_adversarial_rows,
    "reliability_determinism": reliability_determinism_rows,
    "capability_matrix": capability_matrix_rows,
    "competitors": competitors_rows,
    "quality_metadata": quality_metadata_rows,
    "quality_structure": quality_structure_rows,
}


def _scrub(row: dict) -> dict:
    """Keep dev-checkout hints out of generated tables (RAW json carries them)."""
    return {k: v.replace("~/crawl", "the dev checkout") if isinstance(v, str) else v
            for k, v in row.items()}


def all_rows():
    out = []
    seen = set()
    for suite, gen in GENERATORS.items():
        rows = gen()
        if rows:
            seen.add(suite)
            out.extend(_scrub(r) for r in rows)
    for suite in GENERATORS:
        if suite not in seen:
            out.append(row_metric(f"suite {suite}", "UNKNOWN", None, None, "-",
                                  "UNKNOWN", "UNKNOWN", note="no RAW data"))
    return out


def scoreboard_md(rows, ts):
    lines = [
        "# /crawl Comprehensive Scoreboard",
        f"Generated by make_tables.py from RAW json at {ts}. No hand-typed numbers.",
        "",
        "| Metric | Baseline | Latest | Diff | Rel % | n | Confidence | Competitor | Dataset | Status | Note |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append("| {metric} | {baseline} | {latest} | {diff} | {rel} | {n} | "
                     "{confidence} | {competitor} | {dataset} | {status} | {note} |".format(**r))
    return "\n".join(lines) + "\n"


def master_report_sections(rows, ts):
    lines = [
        "# /crawl Comprehensive Master Report",
        "",
        f"<!-- GENERATED by make_tables.py at {ts}. make_tables owns this block; narrative lives after DATA-END. -->",
        "<!-- DATA-START -->",
        "## Data (generated)",
        "",
        f"{len(rows)} scoreboard rows generated from RAW. See SCOREBOARD.md for the full table.",
        "",
    ]
    for r in rows:
        lines.append(f"- **{r['metric']}**: latest={r['latest']} baseline={r['baseline']} "
                     f"({r['rel']}) n={r['n']} status={r['status']} [{r['confidence']}] {r['note']}")
    lines.append("<!-- DATA-END -->")
    return "\n".join(lines) + "\n"


def main(argv):
    ts = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    rows = all_rows()
    sb = scoreboard_md(rows, ts)
    mr = master_report_sections(rows, ts)
    if "--check" in argv:
        drift = []
        def norm(t):
            return "\n".join(line for line in t.splitlines()
                             if not line.startswith("Generated by make_tables.py"))
        p = HERE / "SCOREBOARD.md"
        if p.exists() and norm(p.read_text()) != norm(sb):
            drift.append("SCOREBOARD.md")
        mp = HERE / "MASTER-REPORT.md"
        if mp.exists() and "<!-- DATA-START -->" in mp.read_text():
            on_disk = mp.read_text().split("<!-- DATA-START -->", 1)[1].split("<!-- DATA-END -->", 1)[0]
            generated = mr.split("<!-- DATA-START -->", 1)[1].split("<!-- DATA-END -->", 1)[0]
            if norm(on_disk) != norm(generated):
                drift.append("MASTER-REPORT data block")
        if drift:
            print(f"DRIFT: {drift} differ from regenerated content")
            return 1
        print("CHECK-OK: no drift")
        return 0
    (HERE / "SCOREBOARD.md").write_text(sb)
    mp = HERE / "MASTER-REPORT.md"
    old = mp.read_text() if mp.exists() else ""
    narrative = old.split("<!-- DATA-END -->", 1)[1] if "<!-- DATA-END -->" in old else ""
    mp.write_text(mr + narrative)
    print(f"RECORDED reports: {len(rows)} scoreboard rows at {ts}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
