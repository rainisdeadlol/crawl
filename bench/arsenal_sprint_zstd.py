"""zstd vs gzip vs brotli on the bench/perf.py fixtures.

Ratios + decode throughput for SMALL/MEDIUM/LARGE HTML. No source changes.
"""
from __future__ import annotations

import gzip
import json
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import zstandard as zstd  # noqa: E402
from perf import LARGE, MEDIUM, SMALL, _page  # noqa: E402

FIXTURES = {
    "small(~KB)": SMALL,
    "medium(~KB)": MEDIUM,
    "large(~KB)": LARGE,
    "huge(~MB)": _page("Huge fixture", 18000),
}

results = []
for fname, payload in FIXTURES.items():
    row = {"fixture": fname, "size_kb": round(len(payload) / 1024, 1)}

    def timed(decode_fn, enc: bytes, rounds: int = 50) -> tuple[float, float]:
        decode_fn(enc)  # warm the codec path
        times = []
        for _ in range(rounds):
            t0 = time.perf_counter()
            decode_fn(enc)
            times.append(time.perf_counter() - t0)
        med = statistics.median(times)
        return round(100 * len(enc) / len(payload), 1), round(len(payload) / (med * 1e6))

    # gzip level 9
    enc = gzip.compress(payload, compresslevel=9)
    row["gzip9_ratio_pct"], row["gzip9_MBps"] = timed(gzip.decompress, enc)

    # brotli 11 (what curl_cffi advertises; libcurl build also has it)
    try:
        import brotli  # noqa: F401

        enc = brotli.compress(payload, quality=11)
        row["br11_ratio_pct"], row["br11_MBps"] = timed(brotli.decompress, enc)
    except ImportError:
        row["br11"] = "n/a"

    # zstd levels 1 / 3 / 19
    for lvl in (1, 3, 19):
        enc = zstd.ZstdCompressor(level=lvl).compress(payload)
        dec = zstd.ZstdDecompressor().decompress
        row[f"zstd{lvl}_ratio_pct"], row[f"zstd{lvl}_MBps"] = timed(dec, enc)

    results.append(row)

print(json.dumps(results, indent=1))
Path(__file__).resolve().parents[1] / "bench/results/zstd_fixture.json".write_text(json.dumps(results, indent=1))
