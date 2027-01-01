"""Speed harness: one table of /crawl latency numbers on this machine.

Every row runs against local fixture pages, so the numbers are machine
speed, not network weather. Batch rows use the real worker pool, so this
module needs a ``__main__`` guard: pool children re-import it.

    .venv/bin/python bench/speed.py            # 3 runs per row
    .venv/bin/python bench/speed.py --runs 5
"""
from __future__ import annotations

import argparse
import asyncio
import statistics
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from crawl.adapters.browser import BrowserLauncher, render_html
from crawl.api import crawl, crawl_many
from crawl.schema import CrawlRequest

# Long static text, no script: the render branch cannot fire. The prose is
# deliberately varied: identical repeated sentences get collapsed by the
# extractor's repeated-region pass and the page stops being "long".
STATIC_PROSE = (
    "The static fixture serves a long document so the render branch stays idle. "
    "A harbor crane lifted a copper kettle onto the shipping manifest table. "
    "Nine lanterns burned along the pier while the tide pulled at the moorings. "
    "The archivist catalogued letters from a mill town in the northern valley. "
    "Sparrows nested under the bridge, and the river carried chalk downstream. "
    "A mechanic tightened the flywheel, then measured the gap with a brass gauge. "
    "The orchard keeper pruned rows of plum trees before the first frost arrived. "
    "Sailors traded maps for dried fruit at the market near the old lighthouse. "
    "Every winter the quarry fills with rain, and the frogs return in spring. "
    "The potter shaped a bowl from river clay and left it drying on the shelf. "
    "A librarian stamped each volume, then shelved it beside the atlas collection. "
    "The clockmaker oiled the gears until the minute hand swept smoothly again. "
    "Downstairs, a courier sorted parcels by district and tied them with twine. "
    "The beekeeper smoked the hive before lifting the frames into a cedar box. "
)
STATIC_PAGE = (
    b"<html><head><title>Static fixture</title></head><body><p>"
    + STATIC_PROSE.encode()
    + b"</p></body></html>"
)
# Short text plus inline script: exactly the JS-shell signal the render
# branch exists for.
SHELL_PAGE = (
    b"<html><head><title>Shell fixture</title></head><body>"
    b"<p id='hook'>Loading...</p>"
    b"<script>document.getElementById('hook').textContent = "
    b"'Rendered content from inline JavaScript, long enough to pass the floor.';"
    b"</script></body></html>"
)


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = SHELL_PAGE if self.path.startswith("/shell") else STATIC_PAGE
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


def _request(url: str, i: int) -> CrawlRequest:
    return CrawlRequest(
        schema_version=1,
        url=url,
        request_id=f"speed-{i}",
        deadline_s=30,
        cache_mode="bypass",
        allow_local_fixture=True,
    )


async def _median_ms(work, runs: int) -> float:
    samples = []
    for i in range(runs):
        start = time.perf_counter()
        await work(i)
        samples.append((time.perf_counter() - start) * 1000)
    return statistics.median(samples)


async def _collect(runs: int) -> list[tuple[str, float]]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    rows: list[tuple[str, float]] = []
    try:
        rows.append((
            "single page, static (no render)",
            await _median_ms(lambda i: crawl(_request(f"{base}/static?n={i}", i)), runs),
        ))
        rows.append((
            "single page, JS shell (render)",
            await _median_ms(lambda i: crawl(_request(f"{base}/shell?n={i}", i)), runs),
        ))

        launcher = BrowserLauncher()
        await launcher.start()

        async def warm_render(i: int) -> None:
            await render_html(
                f"{base}/shell?warm={i}", deadline_s=15,
                allow_local_fixture=True, launcher=launcher,
            )

        rows.append(("render, warm browser", await _median_ms(warm_render, runs)))
        await launcher.close()

        requests = [_request(f"{base}/static?b={i}", i) for i in range(8)]
        start = time.perf_counter()
        results = await crawl_many(requests, worker_mode="persistent", max_workers=4)
        elapsed = (time.perf_counter() - start) * 1000
        assert all(r.status == "ok" for r in results), [r.errors for r in results]
        rows.append(("batch of 8 pages, workers=4", elapsed))
    finally:
        server.shutdown()
        server.server_close()
    return rows


def _import_ms() -> float:
    start = time.perf_counter()
    subprocess.run(
        [sys.executable, "-c", "import crawl.pipeline"],
        check=True, capture_output=True,
    )
    return (time.perf_counter() - start) * 1000


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=3, help="runs per timed row")
    args = parser.parse_args(argv)

    rows = [("import crawl.pipeline (fresh process)", _import_ms())]
    rows += asyncio.run(_collect(args.runs))

    print("| row | ms |")
    print("| ---|---|")
    for name, ms in rows:
        print(f"| {name} | {ms:.0f} |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
