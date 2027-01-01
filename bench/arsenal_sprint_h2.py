"""h2 multiplexing: does the SessionPool pattern open N connections where one h2 connection would do?

Local hypercorn h2+TLS server serves the MEDIUM fixture. Two client patterns:
  A) /crawl SessionPool pattern: one curl session per in-flight transfer
  B) single AsyncSession, N concurrent requests (curl multi multiplexes h2)

Count TCP connections during each run via /proc/net/tcp sampling.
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
    """ESTABLISHED TCP connections whose local port == port."""
    n = 0
    for f in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            rows = Path(f).read_text().splitlines()[1:]
        except OSError:
            continue
        for r in rows:
            parts = r.split()
            local = parts[1]
            state = parts[3]
            lp = int(local.rsplit(":", 1)[1], 16)
            if lp == port and state == "01":
                n += 1
    return n


async def run_pattern(port: int, pattern: str) -> dict:
    base = f"https://127.0.0.1:{port}/medium"
    t0 = time.perf_counter()
    if pattern == "A_pool_one_session_each":
        # /crawl's SessionPool: every in-flight transfer checks out its own session
        sessions = [AsyncSession(impersonate="chrome131", verify=False) for _ in range(N)]

        async def fetch(s):
            r = await s.get(base)
            _ = r.content
            await s.close()

        await asyncio.gather(*(fetch(s) for s in sessions))
    else:
        async with AsyncSession(impersonate="chrome131", verify=False) as s:

            async def fetch2():
                r = await s.get(base)
                _ = r.content

            await asyncio.gather(*(fetch2() for _ in range(N)))
    elapsed = (time.perf_counter() - t0) * 1000
    return {"pattern": pattern, "elapsed_ms": round(elapsed, 1)}


def main() -> int:
    # hypercorn h2 server in a subprocess (config: h2 + tls + backlog)
    import socket
    import subprocess
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    cfg = f"""
import asyncio
from hypercorn.config import Config

async def app(scope, receive, send):
    assert scope["type"] == "http"
    headers = [(b"content-type", b"text/html; charset=utf-8")]
    await send({{"type": "http.response.start", "status": 200, "headers": headers}})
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
    cfg_path = Path("/tmp/h2server.py")
    cfg_path.write_text(cfg)
    proc = subprocess.Popen([sys.executable, str(cfg_path)])
    ready = False
    for _ in range(100):
        with socket.socket() as probe:
            probe.settimeout(0.2)
            try:
                probe.connect(("127.0.0.1", port))
                ready = True
                break
            except OSError:
                pass
        time.sleep(0.1)
    if not ready:
        proc.terminate()
        raise RuntimeError("h2 server did not start")
    print("server port", port)

    results = []
    for pattern in ("A_pool_one_session_each", "B_one_multiplexed_session"):
        # warm the connection (local self-signed dev cert: verify=False is
        # intentional, /crawl's real fetches always verify)
        async def warmup():
            async with AsyncSession(impersonate="chrome131", verify=False) as s:
                r = await s.get(f"https://127.0.0.1:{port}/medium")
                _ = r.content
                print("http_version:", r.http_version)
        asyncio.run(warmup())
        peaks = []
        stop = threading.Event()

        def sampler():
            while not stop.is_set():
                peaks.append(count_conns(port))
                time.sleep(0.005)

        th = threading.Thread(target=sampler, daemon=True)
        th.start()
        res = asyncio.run(run_pattern(port, pattern))
        stop.set()
        th.join()
        res["max_concurrent_tcp"] = max(peaks) if peaks else None
        results.append(res)
        print(json.dumps(res))
    Path(__file__).resolve().parents[1] / "bench/results/h2_conns.json".write_text(json.dumps(results, indent=1))
    proc.terminate()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
