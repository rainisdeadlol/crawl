"""Allocator (LD_PRELOAD mimalloc/jemalloc) effect on the extraction batch.

Two probes, each run under 3 allocators (plain / mimalloc / jemalloc):
  1. pure extraction: TrafilaturaExtractPort.extract x N on the LARGE fixture
     (in-process, isolates the allocator from process-spawn overhead)
  2. full crawl_many batch: 16 large pages, 4 workers, pebble processes
     (the real extraction batch path; RSS = self maxrss + children maxrss)

Run with: bench/arsenal_sprint_alloc.py (no args). Writes
bench/results/alloc.json.
"""
from __future__ import annotations

import json
import resource
import statistics
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from perf import LARGE, _request  # noqa: E402

from crawl.adapters.extract import TrafilaturaExtractPort  # noqa: E402
from crawl.api import crawl_many  # noqa: E402

N_EXTRACT = 60
BATCH_PAGES = 16


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(LARGE)))
        self.end_headers()
        self.wfile.write(LARGE)

    def log_message(self, *a):
        pass


def rss_children_kb() -> int:
    return resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss


def probe_extract() -> dict:
    port = TrafilaturaExtractPort()
    # warm the module (import is not part of the measurement)
    port.extract(LARGE, "https://example.com/warm")
    times = []
    for i in range(N_EXTRACT):
        t0 = time.perf_counter()
        port.extract(LARGE, f"https://example.com/p{i}")
        times.append(time.perf_counter() - t0)
    med = statistics.median(times)
    return {"n": N_EXTRACT, "median_ms": round(med * 1000, 1),
            "throughput_pages_per_s": round(N_EXTRACT / (sum(times) / len(times)) / 10, 0),
            "self_maxrss_kb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss}


async def probe_batch_real(base: str) -> dict:
    reqs = [_request(f"{base}/large?b={i}", i) for i in range(BATCH_PAGES)]
    t0 = time.perf_counter()
    results = await crawl_many(reqs, worker_mode="persistent", max_workers=4)
    elapsed = time.perf_counter() - t0
    ok = all(r.status == "ok" for r in results)
    self_kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    child_kb = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    return {"n": BATCH_PAGES, "ok": ok, "wall_ms": round(elapsed * 1000, 1),
            "pages_per_s": round(BATCH_PAGES / elapsed, 2),
            "self_maxrss_kb": self_kb, "children_maxrss_kb": child_kb}


def main() -> int:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        doc = {
            "note": ("allocators are preloaded via LD_PRELOAD by the parent shell; "
                     "this script does not preload them itself"),
            "extract": {}, "batch": {},
        }
        doc["extract"] = probe_extract()
        import asyncio as aio
        doc["batch"] = aio.run(probe_batch_real(base))
        out = Path(__file__).resolve().parents[1] / "bench/results/alloc.json"
        out.write_text(json.dumps(doc, indent=1))
        print(json.dumps(doc, indent=1))
    finally:
        server.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
