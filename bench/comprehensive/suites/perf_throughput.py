"""perf_throughput: pages/s single-thread, worker ladder, and size buckets.

Over the frozen local corpus only, no live URLs. --smoke: 30 page instances,
workers 1/2/4, ~6s CPU. Full: 200 instances, workers 1/2/4/8/16.

Rows are keyed by metric; "workers" or "bucket" carry the ladder/bucket
identity. Every row carries the THERMAL-CLAMPED note: absolute numbers are
inflated 2.4-4x, only relative worker scaling is meaningful. If a level
above 4 workers falls below the 4-worker rate with high variance it is
labeled THERMAL-NOISE in the row, never deleted.

The ladder runs in subprocess workers, not threads: 4 concurrent
trafilatura-rs extraction threads heap-corrupt (reproduced with
CRAWL_PARALLEL_PASSES=0; survives with CRAWL_RS_TRAF=0). Subprocesses match
how the crawl actually deploys workers and are immune to that race.
"""
import argparse
import json
import os
import resource
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import harness

REPO = Path(__file__).resolve().parents[3]
THERMAL_NOTE = ("THERMAL-CLAMPED: box is thermally throttled, absolute "
                "latencies inflated 2.4-4x; only paired A/B deltas valid")

BUCKET_ORDER = {"<10KB": 0, "10-100KB": 1, "100KB-1MB": 2, ">1MB": 3}

# Runs in each worker: 3-page warmup, then timed extractions of its share,
# then one JSON line with the per-page samples and peak RSS.
WORKER = """
import json, resource, sys, time
from crawl.adapters.extract import TrafilaturaExtractPort
port = TrafilaturaExtractPort()
paths = sys.argv[1].split(",")
for _ in range(3):
    port.extract(open(paths[0], "rb").read(),
                 "https://example.test/" + paths[0].rsplit("/", 1)[-1])
samples = []
for p in paths:
    body = open(p, "rb").read()
    t = time.perf_counter()
    port.extract(body, "https://example.test/" + p.rsplit("/", 1)[-1])
    samples.append(round((time.perf_counter() - t) * 1000, 3))
print(json.dumps({"ms": samples,
                  "vmhwm_mb": round(
                      resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)}))
"""


def size_bucket(n_bytes):
    if n_bytes < 10_000:
        return "<10KB"
    if n_bytes < 100_000:
        return "10-100KB"
    if n_bytes < 1_000_000:
        return "100KB-1MB"
    return ">1MB"


def _row(metric, value, **extra):
    return {"metric": metric, "value": value, "thermal": THERMAL_NOTE, **extra}


def corpus_pages():
    root = Path(os.environ.get("CRAWL_CORPUS_DIR") or (Path.home() / "crawl-corpus"))
    manifest = json.loads((root / "MANIFEST.json").read_text())
    pages = [{"name": name, "path": root / name} for name in manifest["files"]]
    for p in pages:
        p["bytes"] = p["path"].stat().st_size
        p["bucket"] = size_bucket(p["bytes"])
    pages.sort(key=lambda p: (BUCKET_ORDER[p["bucket"]], p["name"]))
    return pages


def _sha():
    out = subprocess.run(["/usr/bin/git", "rev-parse", "HEAD"], cwd=REPO,
                         capture_output=True, text=True)
    return out.stdout.strip()[:12] if out.returncode == 0 else "unknown"


def _timed_extract(port, inst):
    t = time.perf_counter()
    port.extract(inst["body"], inst["url"])
    return (time.perf_counter() - t) * 1000


def _ladder_level(paths, w):
    """Run w subprocess workers over `paths`; returns (wall_s, all_ms, peak_rss_mb).

    Wall covers interpreter boot + import + extraction (deployment-real cost
    of running w workers); every level pays the same per-worker boot.
    """
    chunks = [paths[i::w] for i in range(w)]
    wall = time.perf_counter()
    procs = [subprocess.Popen([sys.executable, "-c", WORKER, ",".join(chunk)],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              text=True, cwd=str(REPO), env=os.environ.copy())
             for chunk in chunks]
    for p in procs:
        p.wait()
    wall = time.perf_counter() - wall
    for p in procs:
        if p.returncode != 0:
            raise SystemExit(f"worker exited {p.returncode}: {p.stderr[-400:]}")
    samples, peak = [], 0.0
    for p in procs:
        report = json.loads(p.stdout.read().strip().splitlines()[-1])
        samples.extend(report["ms"])
        peak = max(peak, report["vmhwm_mb"])
    if len(samples) != len(paths):
        raise SystemExit(f"worker lost samples: {len(samples)} of {len(paths)}")
    return wall, samples, peak


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--smoke", action="store_true",
                        help="30 pages, workers 1/2/4, ~6s CPU")
    parser.add_argument("--pages", type=int, help="page instances to measure")
    parser.add_argument("--workers", help="comma list override, e.g. 1,2,4,8")
    args = parser.parse_args(argv)
    n = args.pages or (30 if args.smoke else 200)
    levels = ([int(w) for w in args.workers.split(",")] if args.workers
              else ([1, 2, 4] if args.smoke else [1, 2, 4, 8, 16]))
    pages = corpus_pages()
    if not pages:
        raise SystemExit("no corpus pages: set CRAWL_CORPUS_DIR or ~/crawl-corpus")
    instances = []
    for i in range(n):
        p = dict(pages[i % len(pages)])
        p["body"] = p["path"].read_bytes()
        p["url"] = f"https://example.test/{p['name']}"
        instances.append(p)

    from crawl.adapters.extract import TrafilaturaExtractPort
    port = TrafilaturaExtractPort()
    for _ in range(3):  # warm: lazy trafilatura import on the first page
        port.extract(instances[0]["body"], instances[0]["url"])

    # Single-thread pass: pages/s plus the per-instance samples the buckets reuse.
    ms, wall = [], time.perf_counter()
    for inst in instances:
        ms.append(_timed_extract(port, inst))
    wall = time.perf_counter() - wall
    rows = [_row("throughput_single", {
        "pages_s": round(n / wall, 2), "n": n, "unique_pages": len(pages),
        **harness.stats(ms)})]

    buckets = {}
    for inst, sample in zip(instances, ms):
        buckets.setdefault(inst["bucket"], []).append(sample)
    for bucket in sorted(buckets, key=lambda b: BUCKET_ORDER[b]):
        vals = buckets[bucket]
        rows.append(_row("bucket", {
            "bucket": bucket, "n": len(vals),
            "pages_s": round(len(vals) / (sum(vals) / 1000), 2),
            **harness.stats(vals)}))

    # Worker ladder: subprocess workers, pages/s from wall time, per-page
    # samples for variance, worker peak RSS (VmHWM) at each level.
    paths = [str(inst["path"]) for inst in instances]
    wall_by_w, stats_by_w = {}, {}
    for w in levels:
        wall, samples, peak = _ladder_level(paths, w)
        stats_by_w[w] = harness.stats(samples)
        wall_by_w[w] = wall
        rows.append(_row("worker_ladder", {
            "pages_s": round(n / wall, 2), "n": n, "peak_rss_mb": peak,
            **stats_by_w[w]}, workers=w))

    # Non-monotone level above 4 workers with high variance: label, don't delete.
    if 4 in levels:
        base = wall_by_w[4]
        for row in rows:
            if row["metric"] != "worker_ladder" or row["workers"] in (1, 2, 4):
                continue
            w = row["workers"]
            if wall_by_w[w] < base and stats_by_w[w]["stdev"] > stats_by_w[w]["median"]:
                row["thermal_noise"] = "THERMAL-NOISE (below 4-worker rate)"

    out = harness.record("perf_throughput", rows, {
        "sha": _sha(), "python": sys.version.split()[0], "smoke": args.smoke,
        "n": n, "unique_pages": len(pages), "levels": levels,
        "corpus": str(Path(os.environ.get("CRAWL_CORPUS_DIR")
                           or (Path.home() / "crawl-corpus"))),
        "thermal": THERMAL_NOTE,
        "note": "frozen local files, synthetic URLs, no network; workers are "
                "subprocesses (4-thread trafilatura-rs extraction heap-corrupts)",
    })
    print(f"perf_throughput: {len(rows)} rows, n={n}, workers={levels}, {out}")
    return 0
