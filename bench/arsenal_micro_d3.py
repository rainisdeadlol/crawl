"""Sprint D: URL-normalizer + DNS-resolver candidate benchmarks (scratch deps).

Compares the in-tree crawl._internal.url.normalize() and socket.getaddrinfo
against GitHub candidates installed only into a scratch target dir
(never touched the venv, never touched crawl/ source).
"""
import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, "a scratch target dir")

from crawl._internal.url import normalize  # noqa: E402

URLS = [
    "https://www.example.com/very/deeply/nested/path/segment/with/a/slug?q=1&tag=two#frag",
    "https://EXAMPLE.com/a%2Fb/C%2fd.html?Q=%7Ex%2fy&q=1",
    "http://news.example.com/article/1234567890?output=1&ref=frontpage",
    "https://shop.example.com/category/electronics?q=laptop&sort=price%20asc",
    "https://www.example.com/./to/../resolve/segments/",
    "https://www.example.com:443/default-port",
]


def med(fn, reps=2000, warmup=200):
    for _ in range(warmup):
        fn()
    ts = []
    for _ in range(reps):
        t0 = time.perf_counter_ns()
        fn()
        ts.append(time.perf_counter_ns() - t0)
    ts.sort()
    return ts[len(ts) // 2] / 1000


out = {}

# --- URL normalization ------------------------------------------------------
out["in_tree_normalize_us"] = med(lambda: [normalize(u) for u in URLS], 1000, 100)

import rfc3986  # noqa: E402

rf = rfc3986.uri_reference("https://www.example.com/a/b?q=1&x=2#f")
out["rfc3986_parse_only_us"] = med(lambda: rfc3986.uri_reference("https://www.example.com/a/b?q=1&x=2#f"), 2000, 200)
out["rfc3986_parse_plus_normalize_us"] = med(
    lambda: rfc3986.uri_reference("https://www.example.com/a/b?q=1&x=2#f").unsplit()
    and rfc3986.uri_reference("https://www.example.com/a/b?q=1&x=2#f"),
    2000, 200,
)

import url_normalize  # noqa: E402

out["url_normalize_6urls_us"] = med(lambda: [url_normalize.url_normalize(u) for u in URLS], 500, 50)

# --- DNS resolution ---------------------------------------------------------
import socket  # noqa: E402

out["getaddrinfo_warm_us"] = med(lambda: socket.getaddrinfo("www.example.com", None, type=socket.SOCK_STREAM), 50, 10)


async def _aiodns_probe():
    import aiodns

    resolver = aiodns.DNSResolver()
    # warm the c-ares channel
    await resolver.query("www.example.com", "A")
    ts = []
    for _ in range(30):
        t0 = time.perf_counter_ns()
        await resolver.query("www.example.com", "A")
        ts.append(time.perf_counter_ns() - t0)
    ts.sort()
    out["aiodns_query_warm_us"] = ts[len(ts) // 2] / 1000
    resolver.close()


asyncio.run(_aiodns_probe())
print(json.dumps(out, indent=2))
