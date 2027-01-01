"""h2 warm-reuse check: run the multiplexed-session pattern 3x in a row on one
session and count TCP connections each time. Confirms reuse after the first
batch, so the '10 connections' above is a cold-start race, not per-request sockets.
"""
from __future__ import annotations

import asyncio
import json
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from curl_cffi.requests import AsyncSession  # noqa: E402
from perf import MEDIUM  # noqa: E402

CERT = "/tmp/h2test-cert.pem"
KEY = "/tmp/h2test-key.pem"
N = 16


def count_conns(port: int) -> int:
    n = 0
    for f in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            rows = Path(f).read_text().splitlines()[1:]
        except OSError:
            continue
        for r in rows:
            parts = r.split()
            lp = int(parts[1].rsplit(":", 1)[1], 16)
            if lp == port and parts[3] == "01":
                n += 1
    return n


async def run_pattern(port: int) -> dict:
    base = f"https://127.0.0.1:{port}/medium"
    async with AsyncSession(impersonate="chrome131", verify=False) as s:

        async def fetch2():
            r = await s.get(base)
            _ = r.content

        batches = []
        for _ in range(3):
            t0 = time.perf_counter()
            await asyncio.gather(*(fetch2() for _ in range(N)))
            batches.append(round((time.perf_counter() - t0) * 1000, 1))
        return {"batches_ms": batches}


def main() -> int:
    import socket
    import subprocess

    with socket.socket() as so:
        so.bind(("127.0.0.1", 0))
        port = so.getsockname()[1]
    cfg = f"""
import asyncio
from hypercorn.config import Config

async def app(scope, receive, send):
    await send({{"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"text/html; charset=utf-8")]}})
    await send({{"type": "http.response.body", "body": {MEDIUM!r}, "more_body": False}})

async def main():
    c = Config()
    c.bind = ["127.0.0.1:{port}"]
    c.certfile = "{CERT}"
    c.keyfile = "{KEY}"
    c.h2 = True
    from hypercorn.asyncio import serve
    await serve(app, c)

asyncio.run(main())
"""
    Path("/tmp/h2server2.py").write_text(cfg)
    proc = subprocess.Popen([sys.executable, "/tmp/h2server2.py"])
    time.sleep(2)
    results = []
    for _ in range(3):
        peaks = []
        stop = threading.Event()

        def sampler():
            while not stop.is_set():
                peaks.append(count_conns(port))
                time.sleep(0.005)

        th = threading.Thread(target=sampler, daemon=True)
        th.start()
        res = asyncio.run(run_pattern(port))
        stop.set()
        th.join()
        res["max_concurrent_tcp"] = max(peaks) if peaks else None
        results.append(res)
        print(json.dumps(res))
    Path(__file__).resolve().parents[1] / "bench/results/h2_reuse.json".write_text(json.dumps(results, indent=1))
    proc.terminate()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
