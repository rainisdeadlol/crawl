# asyncio / HTTP-layer alternatives for /crawl

Date: 2026-12-15. Method: GitHub source + changelog + PyPI wheel listings + `gh` metadata + live probes (seconds only, no benchmarks; a background battery was running). /crawl: Python 3.14.11, curl_cffi 0.17.0, patchright, pebble/forkserver.

Verdict table:

| repo | verdict | one-line reason |
|---|---|---|
| MagicStack/uvloop | REJECT | no event-loop-shaped problem in /crawl; loop dispatch is ~1-2 ms of a 73 ms crawl |
| Kludex/zuvloop | REJECT | same premise failure, plus strictly worse import cost (616 ms) |
| MarkusSintonen/pyreqwest | REJECT | no Chrome TLS / JA3 impersonation; cannot replace curl_cffi, which is REQUIRED |
| bmsuisse/httpxr | REJECT | no impersonation; 4 stars; 8 months stale |

## 1. uvloop (MagicStack/uvloop)

What it is: Cython + libuv, drop-in asyncio loop replacement. v0.24.0 (2026-12-08), 11,959 stars, maintained by fantix. Changelog shows steady maintenance: 0.22.0 added CPython 3.14 fixes + free-threading support, 0.23.0 added 3.15 wheels, 0.24.0 upgraded libuv to 1.53.0 and ships cp314/cp314t wheels (verified on PyPI).

License: MIT / Apache-2.0 dual (PyPI classifier: MIT). Passes the gate.

Verified for /crawl:
- cp314 and cp314t wheels exist on PyPI for 0.24.0.
- Live probe: `curl_cffi 0.17.0 AsyncSession(impersonate="chrome")` inside `uvloop.run()` fetched https://example.com with HTTP 200 and no exceptions. The /crawl HTTP stack works under uvloop.
- patchright import works under uvloop. Browser launch under uvloop was NOT tested (inherent ~5.5 s cold launch, background battery running; unverified, noted).
- Import cost: marginal ~27 ms in-process. uvloop imports asyncio itself (verified: after `import uvloop`, `import asyncio` costs 0 ms because it is already loaded), so uvloop does NOT remove /crawl's 151 ms asyncio import.

Most valuable things for /crawl:
1. Zero-code-change drop-in: one `uvloop.run()` at the `asyncio.run()` sites in `crawl/__main__.py`.
2. curl_cffi AsyncSession + impersonation compatibility, verified live.
3. Mature maintainer, 11.9k stars, ABI built for current CPython.

Verdict: **REJECT**. The premise fails. /crawl's loop is thin: a warm medium crawl is 73 ms total, curl fetch-only is 28.7 ms, extraction+structure ~33 ms, leaving ~1-2 ms for everything the event loop does. With a handful of concurrent crawls the loop is mostly idle waiting on libcurl's C-level IO; the heavy work is CPU in pebble processes and trafilatura in Python. Replacing asyncio changes no end-to-end number, and asyncio's 151 ms import stays anyway.

Next step if adopted (not recommended): swap `asyncio.run` to `uvloop.run` at the three `__main__.py` call sites, rerun the `bench/perf.py` matrix, expect ~0 row movement.

## 2. zuvloop (Kludex/zuvloop)

What it is: NOT a stale fork and not a joke. It is an independent rewrite of the uvloop concept in Zig, libuv underneath, by Marcelo Trylesinski (Kludex, Pydantic maintainer). v0.0.22 (2026-11-24), 109 stars, pushed 2026-12-09, actively developed. Explicitly built for Python 3.14 including free-threaded builds (ships cp314t wheels, plus cp315 wheels). Its CI runs CPython's own conformance suites plus pinned upstream suites (aiohttp, uvicorn, anyio, websockets, aioquic, tornado, HTTPX2) with zuvloop swapped underneath; it claims uvloop fails 15 aiohttp tests and then hangs.

License: MIT. Passes the gate.

Most valuable things for /crawl:
1. 3.14-first design matches /crawl's 3.14.11 exactly.
2. Built-in OpenTelemetry loop instrumentation: slow-callback spans, unhandled-exception counters, live loop gauges. This is the one genuinely stealable idea here: loop-level OTel spans for the campaign's tracing work.
3. Drop-in with real asyncio Task objects, so semantics are identical to stdlib.

Measured costs: import 616 ms in-process (vs uvloop's ~27 ms marginal). 109 stars, 0.0.x series.

Verdict: **REJECT**. Same premise failure as uvloop: /crawl does not have a loop problem, and zuvloop is strictly worse on import cost. Not a stale fork, not abandoned, not a joke: real project, MIT, 3.14-first, actively maintained. /crawl just does not need a faster loop.

Next step if adopted (not recommended): none. If the OTel loop-instrumentation idea is wanted, instrument the stdlib loop instead of taking the package.

## 3. pyreqwest (MarkusSintonen/pyreqwest)

What it is: Rust reqwest bindings (PyO3), async + sync clients, httpx compatibility layer for gradual migration, full type hints, free-threading support. v0.16.0 (2026-11-27), 410 stars, pushed 2026-12-15, very active.

License: Apache-2.0. Passes the gate. cp314 wheels exist (verified on PyPI).

Impersonation: **NO.** A full source search of the repo for `impersonate` / JA3 / clienthello returns nothing. reqwest itself does not do Chrome TLS clienthello / JA3 spoofing, and the separate `reqwest-impersonate` crate is yanked on crates.io and not part of pyreqwest. Its TLS is rustls, whose fingerprint is not Chrome's.

Common confusion, verified: the package named `pyreqwest_impersonate` (now renamed to `primp`, deedy5/primp, 646 stars) is a curl_cffi fork and a DIFFERENT project from pyreqwest. It appears in httpxr's benchmark extras only. Fast Python impersonation clients that do exist: curl_cffi and primp.

Most valuable things for /crawl:
1. reqwest-grade performance with a real async API.
2. Mockable testing utilities (ASGI connect, pytest mocker).
3. Apache-2.0, active maintainer, cp314 wheels.

Verdict: **REJECT**. Cannot replace curl_cffi. /crawl's anti-bot stance REQUIRES Chrome TLS impersonation (curl_cffi `impersonate="chrome"`), which this library cannot do regardless of speed.

Next step if adopted: n/a for the fetch layer. If non-impersonated API fetches are ever needed, this is a candidate, but /crawl does not have that need today.

## 4. httpxr (bmsuisse/httpxr)

What it is: a 1:1 Rust port of the httpx API via PyO3 + reqwest/tokio, zero Python dependencies, sync + async, with big-data extensions (gather, paginate). v0.30.24 (2026-03-08), 4 stars, last push 2026-04-02 (8 months stale). The README states the project is AI-generated (Claude Opus 4.6, human oversight).

License: MIT OR Apache-2.0 dual. Passes the gate.

Python: README badge says 3.10-3.13, but PyPI 0.30.24 ships cp314 wheels (verified) — badge is stale.

Impersonation: **NO.** TLS is rustls + native-tls via reqwest, no JA3 spoofing anywhere in the source. Its own benchmark table lists curl_cffi and pyreqwest_impersonate as comparison subjects, which confirms its role: an httpx replacement, not a curl_cffi replacement.

Most valuable things for /crawl:
1. httpx API compatibility (httpxr.compat shim exists).
2. Zero Python dependencies.
3. cp314 wheels ship.

Verdict: **REJECT**. No impersonation (fatal), 4 stars, 8 months stale, single-purpose AI experiment project.

Next step if adopted: n/a.

## does replacing asyncio even pay here

The honest math, from the repo's own baseline (bench/results/baseline.json, 2026-12-15, this machine, 7 runs):

- Shipped medians are 4.0 / 6.3 / 30.6 ms per page (see README benchmarks); the event loop's contribution is ~1-2 ms of that. Even a 10x faster loop saves under 1 ms.
- Warm sequential: 65 ms. Steady-state batch throughput: 16-25 pps. Loop dispatch is a rounding error at this load.
- Loop workload: ~61 asyncio call sites in `crawl/pipeline.py` (to_thread, wrap_future, wait_for, gather) plus pebble scheduling. stdlib asyncio already dispatches ~1.1M call_soon/s (zuvloop's own benchmark table); /crawl's concurrency is a handful of crawls, and libcurl IO happens in C inside curl_cffi regardless of which loop drives it.
- asyncio import: 151 ms, one-time per process. uvloop/zuvloop do not remove it (both import asyncio themselves; verified live). The forkserver children paid ~870 ms re-import of crawl.pipeline each, and loop choice does not touch that either (since fixed by pool reuse).
- Where the campaign's real time goes, all loop-unrelated: the thin-page ladder fix (297x), lever 2 dedup hash (6.9x), per-child pool re-import (~870 ms/child, since fixed by pool reuse), browser launch (5,477 ms, inherent).

Conclusion: replacing asyncio buys ~0 ms on this engine. Keep stdlib asyncio. The one loop-adjacent change worth making was not a loop: avoiding the per-child re-import (module-level pool reuse with idle reap, shipped).

Caveats: all probes were seconds-scale (background battery + benchmark child on the machine); patchright browser launch under uvloop is import-verified only.
