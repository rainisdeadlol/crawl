"""Performance campaign harness: the full measurement matrix.

Categories (each with median, p95, and a quality fingerprint):

- single static pages: small (~1 KB), medium (~50 KB), large (~700 KB)
- JavaScript-heavy pages: cold browser, warm render
- batches at worker counts 1/2/4/8 (throughput)
- cold-start CLI execution (fresh process, end to end)
- warm repeated crawling (sequential in one process, warmup excluded)

Quality fingerprint per row: extracted text char count plus a sha over
(text, title, links) so any extraction change trips a diff. Results land
as JSON in bench/results/<label>.json for before/after comparison.

    .venv/bin/python bench/perf.py --runs 7 --label baseline
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import statistics
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from crawl.adapters.browser import BrowserLauncher, render_html
from crawl.api import crawl, crawl_many
from crawl.schema import CrawlRequest

RESULTS_DIR = Path(__file__).parent / "results"

# Varied prose blocks so the extractor's repeated-region pass never
# collapses the page into something small. Seeded from the fixture style:
# concrete, varied sentences.
_PROSE = [
    "The harbor crane lifted a copper kettle onto the shipping manifest table.",
    "Nine lanterns burned along the pier while the tide pulled at the moorings.",
    "The archivist catalogued letters from a mill town in the northern valley.",
    "Sparrows nested under the bridge, and the river carried chalk downstream.",
    "A mechanic tightened the flywheel, then measured the gap with a brass gauge.",
    "The orchard keeper pruned rows of plum trees before the first frost arrived.",
    "Sailors traded maps for dried fruit at the market near the old lighthouse.",
    "Every winter the quarry fills with rain, and the frogs return in spring.",
    "The potter shaped a bowl from river clay and left it drying on the shelf.",
    "A librarian stamped each volume, then shelved it beside the atlas collection.",
    "The clockmaker oiled the gears until the minute hand swept smoothly again.",
    "Downstairs, a courier sorted parcels by district and tied them with twine.",
    "The beekeeper smoked the hive before lifting the frames into a cedar box.",
    "Ferry schedules were chalked on a slate beside the ticket window each dawn.",
]


def _page(title: str, paragraphs: int, script: str = "") -> bytes:
    body = "".join(
        f"<p>{_PROSE[(i * 7 + len(title)) % len(_PROSE)]} "
        f"{_PROSE[(i * 3 + 5) % len(_PROSE)]}</p>"
        for i in range(paragraphs)
    )
    return (
        f"<html><head><title>{title}</title></head><body>{body}"
        f"<script>{script}</script></body></html>"
    ).encode()


SMALL = _page("Small fixture", 2)
MEDIUM = _page("Medium fixture", 60)
LARGE = _page("Large fixture", 900)
SHELL = _page(
    "Shell fixture", 1,
    "document.getElementById('hook').textContent = "
    "'Rendered content from inline JavaScript, long enough to pass the floor.';",
)


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        for name, body in (
            ("/small", SMALL), ("/medium", MEDIUM), ("/large", LARGE),
            ("/shell", SHELL),
        ):
            if self.path.startswith(name):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
        self.send_response(404)
        self.end_headers()

    def log_message(self, format, *args):
        pass


def _request(url: str, i: int) -> CrawlRequest:
    return CrawlRequest(
        schema_version=1, url=url, request_id=f"perf-{i}",
        deadline_s=45, cache_mode="bypass", allow_local_fixture=True,
    )


def _quality(result) -> dict:
    text = str(result.fields.get("text") or "")
    key = "|".join((
        text[:200], text[-200:], str(result.fields.get("title") or ""),
        ",".join(list(result.fields.get("links") or [])[:5]),
    ))
    return {
        "chars": len(text),
        "sha": hashlib.sha1(key.encode()).hexdigest()[:12],
        "status": result.status,
    }


async def _timed(work, runs: int, warmup: int = 1) -> dict:
    for i in range(warmup):
        await work(i)
    samples = []
    for i in range(runs):
        start = time.perf_counter()
        await work(i)
        samples.append((time.perf_counter() - start) * 1000)
    return {"median_ms": round(statistics.median(samples), 1),
            "p95_ms": round(sorted(samples)[max(0, int(len(samples) * 0.95) - 1)], 1),
            "n": runs}


def _stats(samples: list[float]) -> dict:
    return {"median_ms": round(statistics.median(samples), 1),
            "p95_ms": round(sorted(samples)[max(0, int(len(samples) * 0.95) - 1)], 1),
            "n": len(samples)}


async def _collect(runs: int) -> list[dict]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    rows: list[dict] = []
    try:
        # --- single pages by size ------------------------------------
        for name, path in (("small", "/small"), ("medium", "/medium"),
                           ("large", "/large")):
            async def one(i, path=path):
                r = await crawl(_request(f"{base}{path}?n={i}", i))
                return r

            first = await one(0)
            q = _quality(first)
            timing = await _timed(one, runs)
            rows.append({"category": "single", "config": name, **timing,
                         "throughput_pps": round(1000 / timing["median_ms"], 1),
                         "quality": q})

        # --- JavaScript-heavy ----------------------------------------
        cold_start = time.perf_counter()
        r = await crawl(_request(f"{base}/shell?cold=1", 0))
        rows.append({"category": "js", "config": "cold browser",
                     "median_ms": round((time.perf_counter() - cold_start) * 1000, 1),
                     "p95_ms": None, "n": 1, "quality": _quality(r)})

        launcher = BrowserLauncher()
        await launcher.start()

        async def warm(i):
            return await render_html(
                f"{base}/shell?warm={i}", deadline_s=15,
                allow_local_fixture=True, launcher=launcher,
            )

        rows.append({"category": "js", "config": "warm render",
                     **await _timed(warm, runs)})
        await launcher.close()

        # --- batches at worker counts --------------------------------
        for workers in (1, 2, 4, 8):
            requests = [_request(f"{base}/medium?b{workers}={i}", i)
                        for i in range(workers * 4)]
            start = time.perf_counter()
            results = await crawl_many(
                requests, worker_mode="persistent", max_workers=workers,
            )
            elapsed = (time.perf_counter() - start) * 1000
            assert all(r.status == "ok" for r in results), [
                r.errors for r in results if r.status != "ok"]
            rows.append({
                "category": "batch", "config": f"4x medium, workers={workers}",
                "median_ms": round(elapsed, 1), "p95_ms": None, "n": 1,
                "throughput_pps": round(len(requests) / (elapsed / 1000), 1),
                "quality": {k: _quality(results[0])[k] for k in ("chars", "sha")},
            })

        # --- warm reused pool (pool_cache) -----------------------------
        cache: dict = {}
        for round_no in range(3):
            requests = [_request(f"{base}/medium?warm={round_no}_{i}", i)
                        for i in range(16)]
            start = time.perf_counter()
            results = await crawl_many(
                requests, worker_mode="persistent", max_workers=4,
                pool_cache=cache,
            )
            elapsed = (time.perf_counter() - start) * 1000
            assert all(r.status == "ok" for r in results), [
                r.errors for r in results if r.status != "ok"]
            rows.append({
                "category": "batch", "config": f"16x medium, w4, "
                f"reused pool, call {round_no + 1}",
                "median_ms": round(elapsed, 1), "p95_ms": None, "n": 1,
                "throughput_pps": round(16 / (elapsed / 1000), 1),
                "quality": {k: _quality(results[0])[k] for k in ("chars", "sha")},
            })

        # --- warm repeated crawling -----------------------------------
        async def rep(i):
            return await crawl(_request(f"{base}/medium?w={i}", i))

        first = await rep(0)
        timing = await _timed(rep, max(runs, 10), warmup=2)
        rows.append({"category": "warm", "config": "sequential medium",
                     **timing, "quality": _quality(first)})
    finally:
        server.shutdown()
        server.server_close()
    return rows


def _cold_cli(base: str, runs: int) -> dict:
    """Fresh-process CLI run: import + fetch + extract + print, wall time."""
    cli = str(Path(sys.executable).parent / "crawl")
    samples = []
    q = None
    for i in range(runs):
        start = time.perf_counter()
        proc = subprocess.run(
            [cli, f"{base}/small?cli={i}", "--allow-local-fixture",
             "--cache-mode", "bypass"],
            capture_output=True, text=True, timeout=60,
        )
        samples.append((time.perf_counter() - start) * 1000)
        if proc.returncode == 0 and q is None:
            line = proc.stdout.strip().splitlines()[-1]
            parsed = json.loads(line)
            q = {"chars": len(str(parsed["fields"].get("text") or "")),
                 "status": parsed["status"]}
    return {"category": "cold-start", "config": "CLI, fresh process",
            **_stats(samples), "quality": q}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=7)
    parser.add_argument("--label", default=time.strftime("%Y%m%d-%H%M%S"))
    parser.add_argument("--skip-cli", action="store_true")
    args = parser.parse_args(argv)

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    f"http://127.0.0.1:{server.server_address[1]}"

    doc: dict = {"label": args.label, "rows": []}
    server.shutdown()

    # import timing (clean subprocess, 3 samples)
    samples = []
    for _ in range(3):
        start = time.perf_counter()
        subprocess.run([sys.executable, "-c", "import crawl.pipeline"],
                       check=True, capture_output=True)
        samples.append((time.perf_counter() - start) * 1000)
    doc["rows"].append({"category": "import",
                        "config": "crawl.pipeline, fresh process",
                        **_stats(samples)})

    doc["rows"] += asyncio.run(_collect(args.runs))
    if not args.skip_cli:
        server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base2 = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            doc["rows"].append(_cold_cli(base2, max(3, args.runs - 3)))
        finally:
            server.shutdown()
            server.server_close()

    RESULTS_DIR.mkdir(exist_ok=True)
    out = RESULTS_DIR / f"{args.label}.json"
    out.write_text(json.dumps(doc, indent=1))
    print(f"# {out}")
    print("| category | config | median ms | p95 ms | throughput | quality |")
    print("|---|---|---:|---:|---:|---|")
    for r in doc["rows"]:
        q = r.get("quality") or {}
        print(f"| {r['category']} | {r['config']} | {r['median_ms']} | "
              f"{r.get('p95_ms') or '-'} | {r.get('throughput_pps') or '-'} | "
              f"{q.get('status', '')} {q.get('chars', '')}c {q.get('sha', '')} |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
