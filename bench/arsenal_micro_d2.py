"""Sprint D follow-up: per-record call counts + timing of the hot micro-sites.

Instruments one real crawl (large fixture) with call counters and time
accumulators, then re-measures the is_challenge fast path without the
per-rep copy bug, plus the decode/lower breakdown. Also captures the
trafilatura share of the same cProfile run.
"""
from __future__ import annotations

import asyncio
import cProfile
import json
import sys
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bench.perf import LARGE, _Handler  # noqa: E402
from crawl.schema import CrawlRequest  # noqa: E402

RESULTS = Path(__file__).parent / "results" / "arsenal_micro_d_followup.json"

# --- counters ---------------------------------------------------------------
from crawl import pipeline as _pipe  # noqa: E402
from crawl.adapters import flaresolverr as _fs  # noqa: E402

counts = {}
times = {}

_real_is_challenge = _fs.is_challenge
_real_js_shell = _pipe._looks_like_js_shell

from crawl.adapters import extract as _ex  # noqa: E402

_real_parse = _ex.lxml_html.fromstring


def _timed(name, fn):
    t0 = time.perf_counter_ns()
    r = fn()
    times[name] = times.get(name, 0) + time.perf_counter_ns() - t0
    return r


def _counted(name, fn):
    counts[name] = counts.get(name, 0) + 1
    return fn


def fake_is_challenge(body):
    counts["is_challenge"] = counts.get("is_challenge", 0) + 1
    return _timed("is_challenge", lambda: _real_is_challenge(body))


def fake_js_shell(body, text):
    counts["js_shell"] = counts.get("js_shell", 0) + 1
    return _timed("js_shell", lambda: _real_js_shell(body, text))


def fake_parse(html):
    counts["lxml_parse"] = counts.get("lxml_parse", 0) + 1
    return _timed("lxml_parse", lambda: _real_parse(html))


# pipeline.run uses from-imports: flaresolverr.is_challenge is bound in
# pipeline's namespace, so patch there too
_fs.is_challenge = fake_is_challenge
_pipe.is_challenge = fake_is_challenge
_pipe._looks_like_js_shell = fake_js_shell
_ex.lxml_html.fromstring = fake_parse


def med(fn, reps=200, warmup=20, *args, **kwargs):
    for _ in range(warmup):
        fn(*args, **kwargs)
    ts = []
    for _ in range(reps):
        t0 = time.perf_counter_ns()
        fn(*args, **kwargs)
        ts.append(time.perf_counter_ns() - t0)
    ts.sort()
    return ts[len(ts) // 2] / 1000.0


def main():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    req = CrawlRequest(schema_version=1, url=f"http://127.0.0.1:{port}/large",
                       request_id="micro-d2", deadline_s=45, cache_mode="bypass",
                       allow_local_fixture=True)

    from crawl.api import crawl

    prof = cProfile.Profile()
    prof.enable()
    result = asyncio.run(crawl(req))
    prof.disable()
    srv.shutdown()

    trafilatura_entries = []
    from pstats import Stats
    st = Stats(prof)
    for (file, line, name), (cc, nc, tt, ct, callers) in st.stats.items():
        if "trafilatura" in file:
            trafilatura_entries.append((name, round(tt, 4), round(ct, 4), nc))
    trafilatura_entries.sort(key=lambda e: -e[1])

    # --- is_challenge fast path, no per-rep copy ---
    big = LARGE * 40  # pre-built, 5.6MB

    def fast_path_5_6MB():
        if len(big) > 512_000:
            return False
        return True

    fast_path = med(fast_path_5_6MB, 500, 50)

    # decode+lower vs marker scan split on 141KB
    body = LARGE
    decode_lower = med(lambda: body.decode("utf-8", "ignore").lower(), 1000, 100)
    text = body.decode("utf-8", "ignore").lower()
    markers = ("just a moment", "cf-chl", "cf-browser-verification", "_sec/verify", "verify?provider=interstitial")
    marker_scan = med(lambda: sum(m in text for m in markers), 1000, 100)

    # is_challenge call count/timing from the instrumented crawl
    out = {
        "crawl_status": result.status,
        "crawl_text_chars": len(result.fields.get("text") or ""),
        "counts_per_record": counts,
        "times_per_record_ms": {k: round(v / 1e6, 3) for k, v in times.items()},
        "is_challenge_fast_path_5_6MB": fast_path,
        "is_challenge_decode_lower_141KB": decode_lower,
        "is_challenge_marker_scan": marker_scan,
        "trafilatura_entries_top10": trafilatura_entries[:10],
        "trafilatura_total_tt_s": round(sum(e[1] for e in trafilatura_entries), 4),
    }
    RESULTS.write_text(json.dumps(out, indent=2))
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
