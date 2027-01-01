"""perf_memory: RSS growth over sequential extraction (leak slope).

Extracts corpus pages sequentially in ONE process, samples VmHWM/VmRSS
every 20 pages, fits a line to RSS vs pages, reports bytes/page. A slope
near 0 = no leak. gc.get_stats() delta before/after.
"""
import argparse
import gc
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import harness

from crawl.adapters.extract import TrafilaturaExtractPort


def corpus_pages(limit):
    root = Path(os.environ.get("CRAWL_CORPUS_DIR") or (Path.home() / "crawl-corpus"))
    manifest = json.loads((root / "MANIFEST.json").read_text())
    pages = sorted(root / name for name in manifest["files"])
    return pages[:limit]


def pages_for(limit, corpus):
    """Corpus pages, or WCXB dev pages when the corpus is too small."""
    pages = corpus_pages(limit)
    if corpus == "wcxb" or len(pages) < limit:
        pages = harness.wcxb_pages(limit)
    return pages


def vm_kb(field):
    for line in Path("/proc/self/status").read_text().splitlines():
        if line.startswith(field + ":"):
            return int(line.split()[1])  # kB
    return None


def slope_bytes_per_page(series):
    """series: list of (page_index, rss_bytes). Least-squares fit."""
    n = len(series)
    if n < 2:
        return 0.0
    xs = [p for p, _ in series]
    ys = [b for _, b in series]
    mx, my = sum(xs) / n, sum(ys) / n
    denom = sum((x - mx) ** 2 for x in xs)
    if denom == 0:
        return 0.0
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / denom


def main(args):
    ap = argparse.ArgumentParser()
    ap.add_argument("--pages", type=int, default=2000)
    ap.add_argument("--corpus", choices=["corpus", "wcxb"], default="corpus")
    ap.add_argument("--smoke", action="store_true")
    ns = ap.parse_args(args)
    pages = pages_for(200 if ns.smoke else ns.pages, ns.corpus)
    port = TrafilaturaExtractPort()
    gc_before = sum(s["collections"] for s in gc.get_stats())
    series = []
    for i, page in enumerate(pages, 1):
        port.extract(harness.read_page_bytes(page), f"https://mem.test/{page.name}")
        if i % 20 == 0:
            rss = vm_kb("VmRSS")
            if rss is not None:
                series.append((i, rss * 1024))
    gc_after = sum(s["collections"] for s in gc.get_stats())
    rows = [{
        "metric": "rss_slope_bytes_per_page",
        "value": round(slope_bytes_per_page(series), 1),
        "series": series,
        "pages_extracted": len(pages),
        "hwm_kb_end": vm_kb("VmHWM"),
        "gc_collections_delta": gc_after - gc_before,
    }]
    harness.record("perf_memory", rows, {"sample_every": 20})
    print(f"perf_memory: {len(pages)} pages, slope "
          f"{rows[0]['value']} bytes/page, HWM {rows[0]['hwm_kb_end']} kB")


if __name__ == "__main__":
    main(sys.argv[1:])
