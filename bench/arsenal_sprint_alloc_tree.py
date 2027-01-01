"""Aggregate RSS of the whole process tree during a crawl_many batch.

Samples /proc for self + descendants' VmRSS (peak and average) so the
LD_PRELOAD allocator delta is measured across the pebble workers, not just
the parent. Run from the parent under a plain / mimalloc / jemalloc shell.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from perf import LARGE, _request  # noqa: E402

from crawl.api import crawl_many  # noqa: E402


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(LARGE)))
        self.end_headers()
        self.wfile.write(LARGE)

    def log_message(self, *a):
        pass


def tree_pids(root: int) -> set[int]:
    pids = {root}
    # one pass: children map from /proc/*/stat
    children: dict[int, list[int]] = {}
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            stat = Path(f"/proc/{entry}/stat").read_text()
        except OSError:
            continue
        ppid = int(stat.rsplit(")", 1)[1].split()[1])
        children.setdefault(ppid, []).append(int(entry))
    queue = [root]
    while queue:
        p = queue.pop()
        for c in children.get(p, ()):
            if c not in pids:
                pids.add(c)
                queue.append(c)
    return pids


def sample_tree() -> tuple[int, int]:
    """(count, total_kb) of live RSS in the tree."""
    total = 0
    n = 0
    for pid in tree_pids(os.getpid()):
        try:
            for line in Path(f"/proc/{pid}/status").read_text().splitlines():
                if line.startswith("VmRSS:"):
                    total += int(line.split()[1])
                    n += 1
                    break
        except OSError:
            pass
    return n, total


def main() -> int:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        import asyncio

        async def run():
            reqs = [_request(f"{base}/large?b={i}", i) for i in range(16)]
            stop = threading.Event()
            peaks = []
            avgs = []

            def sampler():
                samples = []
                while not stop.is_set():
                    n, total = sample_tree()
                    samples.append(total)
                    peaks.append(total)
                    time.sleep(0.02)
                avgs.append(sum(samples) / max(1, len(samples)))

            th = threading.Thread(target=sampler, daemon=True)
            th.start()
            t0 = time.perf_counter()
            results = await crawl_many(reqs, worker_mode="persistent", max_workers=4)
            elapsed = time.perf_counter() - t0
            stop.set()
            th.join()
            ok = all(r.status == "ok" for r in results)
            return {"n": len(reqs), "ok": ok, "wall_ms": round(elapsed * 1000, 1),
                    "pages_per_s": round(len(reqs) / elapsed, 2),
                    "tree_rss_peak_kb": max(peaks) if peaks else None,
                    "tree_rss_avg_kb": round(avgs[0]) if avgs else None}

        doc = asyncio.run(run())
        out = Path(__file__).resolve().parents[1] / "bench/results/alloc_tree.json"
        out.write_text(json.dumps(doc, indent=1))
        print(json.dumps(doc, indent=1))
    finally:
        server.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
