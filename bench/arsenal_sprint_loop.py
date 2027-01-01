"""Event-loop share on the extraction batch path + uvloop vs asyncio.

Two measurements:
1. cProfile of one crawl (medium fixture): where does time go — the asyncio
   loop, the fetch, or the extraction? Extraction is sync CPU on the loop.
2. In-process batch (16 medium, shared_limiters=True -> asyncio.gather path,
   the same path crawl_frontier uses): wall time under asyncio.run vs
   uvloop.run.

No source changes; runs against the local fixture server.
"""
from __future__ import annotations

import asyncio
import cProfile
import json
import pstats
import sys
import threading
import time
from collections import defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from perf import MEDIUM, _request  # noqa: E402

from crawl.api import crawl, crawl_many  # noqa: E402


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(MEDIUM)))
        self.end_headers()
        self.wfile.write(MEDIUM)

    def log_message(self, *a):
        pass


def profile_one(base: str) -> dict:
    """One warm crawl under cProfile; attribute time to asyncio vs the rest."""
    asyncio.run(crawl(_request(f"{base}/?w=0", 0)))  # warm imports
    coro = crawl(_request(f"{base}/?p=1", 0))
    pr = cProfile.Profile()
    pr.enable()
    asyncio.run(coro)
    pr.disable()
    stats = pstats.Stats(pr)
    by_file = defaultdict(float)
    for (file, line, func), (cc, nc, tt, ct, callers) in stats.stats.items():
        by_file[file.replace("\\", "/")] += ct
    total = sum(by_file.values())
    out = {"total_profiled_s": round(total, 3)}
    for f, t in sorted(by_file.items(), key=lambda kv: -kv[1])[:8]:
        out[f.split("/crawl/")[-1]] = round(t, 3)
    return out


async def batch_one(base: str, n: int) -> float:
    reqs = [_request(f"{base}/?b={i}", i) for i in range(n)]
    t0 = time.perf_counter()
    results = await crawl_many(reqs, shared_limiters={})
    elapsed = time.perf_counter() - t0
    assert all(r.status == "ok" for r in results), [r.errors for r in results if r.status != "ok"]
    return elapsed


def bench_loop(base: str, n: int) -> dict:
    # asyncio baseline: 5 runs, median
    samples = []
    for i in range(5):
        samples.append(asyncio.run(batch_one(base, n)))
    base_med = sorted(samples)[len(samples) // 2]
    # uvloop: fresh loop per run (uvloop.run cannot nest inside a running loop)
    import uvloop
    uv_samples = []
    for i in range(5):
        loop = uvloop.new_event_loop()
        try:
            uv_samples.append(loop.run_until_complete(batch_one(base, n)))
        finally:
            loop.close()
    uv_med = sorted(uv_samples)[len(uv_samples) // 2]
    return {
        "batch": f"{n} medium pages, in-process gather (shared_limiters)",
        "asyncio_median_ms": round(base_med * 1000, 1),
        "uvloop_median_ms": round(uv_med * 1000, 1),
        "delta_pct": round(100 * (uv_med - base_med) / base_med, 1),
    }


def main() -> int:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        prof = profile_one(base)
        print("PROFILE(1 medium crawl):", json.dumps(prof, indent=1))
        loop = bench_loop(base, 16)
        print("LOOP:", json.dumps(loop, indent=1))
        doc = {"profile_single_crawl": prof, "batch_loop": loop}
        out = Path(__file__).resolve().parents[1] / "bench/results/loop_share.json"
        out.write_text(json.dumps(doc, indent=1))
        print("wrote", out)
    finally:
        server.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
