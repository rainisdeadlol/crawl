"""Does curl_cffi decode zstd/brotli natively? Local server test.

Serves the perf fixture compressed with each codec; curl_cffi fetches and we
compare the decoded body hash to the raw fixture. Also records http_version
and what Accept-Encoding a chrome131 impersonation sends on the wire.
"""
from __future__ import annotations

import asyncio
import gzip
import hashlib
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import brotli  # noqa: E402
import zstandard as zstd  # noqa: E402
from curl_cffi.requests import AsyncSession  # noqa: E402
from perf import LARGE, MEDIUM, SMALL  # noqa: E402

CODECS = {
    "gzip": gzip.compress,
    "br": lambda b: brotli.compress(b, quality=11),
    "zstd": zstd.ZstdCompressor(level=3).compress,
}
RAW = {"small": SMALL, "medium": MEDIUM, "large": LARGE}
ENCODED = {c: {s: f(p) for s, p in RAW.items()} for c, f in CODECS.items()}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        codec, size = self.path.strip("/").split("/")
        body = ENCODED[codec][size]
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Encoding", codec)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


async def main():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    ok = True
    async with AsyncSession(impersonate="chrome131") as s:
        for codec in ("gzip", "br", "zstd"):
            for size in ("small", "medium", "large"):
                r = await s.get(f"{base}/{codec}/{size}")
                match = hashlib.sha1(r.content).hexdigest() == hashlib.sha1(RAW[size]).hexdigest()
                ok = ok and match
                print(f"{codec:5s} {size:7s} status={r.status_code} "
                      f"http_version={r.http_version} "
                      f"content_len={len(r.content)} matches={match}")
    server.shutdown()
    print("ALL_MATCH" if ok else "MISMATCH")

    async with AsyncSession(impersonate="chrome131") as s2:
        r = await s2.get("https://httpbin.org/headers")
    print("DEFAULT_ACCEPT_ENCODING:", r.json()["headers"]["Accept-Encoding"])


asyncio.run(main())
