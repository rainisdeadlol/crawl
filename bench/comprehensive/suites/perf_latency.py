"""perf_latency: cold/warm/startup ladder, TTFB, and stage attribution.

--smoke: 3 reps, ~6s CPU. Full run: 7 reps.
All absolute numbers are inflated 2.4-4x by the thermal clamp; only paired
cold/warm A/B deltas are meaningful. Cold and warm samples are interleaved
(ABBA) so drift hits both arms equally.
"""
import argparse
import cProfile
import http.client
import json
import os
import pstats
import subprocess
import sys
import threading
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import harness

REPO = Path(__file__).resolve().parents[3]
THERMAL_NOTE = ("THERMAL-CLAMPED: box is thermally throttled, absolute "
                "latencies inflated 2.4-4x; only paired A/B deltas valid")

COLD_SCRIPT = """
import sys, time
from crawl.adapters.extract import TrafilaturaExtractPort
body = open(sys.argv[1], "rb").read()
port = TrafilaturaExtractPort()
t = time.perf_counter()
port.extract(body, "https://example.test/" + sys.argv[2])
print((time.perf_counter() - t) * 1000)
"""


def corpus_pages():
    root = Path(os.environ.get("CRAWL_CORPUS_DIR") or (Path.home() / "crawl-corpus"))
    manifest = json.loads((root / "MANIFEST.json").read_text())
    return sorted((name, root / name, info.get("bytes", 0))
                  for name, info in manifest["files"].items())


def _row(metric, value, **extra):
    return {"metric": metric, "value": value, "unit": "ms",
            "thermal": THERMAL_NOTE, **extra}


def _subprocess_ms(argv, timeout=120):
    t = time.perf_counter()
    subprocess.run(argv, capture_output=True, timeout=timeout, check=True)
    return (time.perf_counter() - t) * 1000


def _subprocess_stdout(argv, timeout=120):
    return subprocess.run(argv, capture_output=True, text=True,
                          timeout=timeout, check=True).stdout


def _sha():
    out = subprocess.run(["/usr/bin/git", "rev-parse", "HEAD"], cwd=REPO,
                         capture_output=True, text=True)
    return out.stdout.strip()[:12] if out.returncode == 0 else "unknown"


def cli_argv():
    venv_crawl = Path(sys.executable).parent / "crawl"
    return [str(venv_crawl), "--version"] if venv_crawl.exists() else [
        sys.executable, "-m", "crawl", "--version"]


class _Quiet(SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass


def measure_ttfb(page, reps):
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0), partial(_Quiet, directory=str(page.parent)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        port = server.server_address[1]
        samples = []
        for _ in range(reps):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
            t = time.perf_counter()
            conn.request("GET", "/" + page.name)
            resp = conn.getresponse()
            samples.append((time.perf_counter() - t) * 1000)
            resp.read()  # drain after TTFB so the handler thread exits clean
            conn.close()
        return samples
    finally:
        server.shutdown()
        server.server_close()


def _owner(file):
    if "/site-packages/" in file:
        return file.split("/site-packages/", 1)[1].split("/", 1)[0]
    if "/crawl/" in file:
        return "crawl"
    if not file or file.startswith("<") or file == "~":
        return "builtin"
    return "other"


def stage_profile(port, body, url, page_name):
    # warroom.discover profiles WCXB pages through bench.diffkit, not the
    # frozen corpus, so it cannot attribute the measured input; cProfile here.
    saved = {k: os.environ.get(k) for k in ("CRAWL_PARALLEL_PASSES",
                                            "CRAWL_OVERLAP_DOM")}
    os.environ["CRAWL_PARALLEL_PASSES"] = "0"  # main-thread attribution, like warroom
    os.environ["CRAWL_OVERLAP_DOM"] = "0"
    try:
        pr = cProfile.Profile()
        pr.enable()
        port.extract(body, url)
        pr.disable()
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    stats = pstats.Stats(pr)
    total = stats.total_tt
    rows = []
    for (file, line, name), (cc, nc, tt, ct, callers) in stats.stats.items():
        if ct < 0.0005:  # sub-0.5ms cumulative: ranking noise
            continue
        rows.append({
            "cum_ms": round(ct * 1000, 2),
            "cum_share_pct": round(ct / total * 100, 2) if total else 0.0,
            "own_ms": round(tt * 1000, 2),
            "own_share_pct": round(tt / total * 100, 2) if total else 0.0,
            "ncalls": nc,
            "owner": _owner(file),
            "func": f"{file.split('/')[-1]}:{line}:{name}",
        })
    rows.sort(key=lambda r: -r["cum_ms"])
    # Own time is disjoint across functions, so the crawl-owned own-time share
    # is a true percentage; cumulative shares of nested frames double-count.
    own_crawl = sum(tt for (file, line, name), (cc, nc, tt, ct, callers)
                    in stats.stats.items() if _owner(file) == "crawl")
    crawl_share = round(own_crawl / total * 100, 2) if total else 0.0
    out = [_row(f"stages.{r['owner']}.{r['func']}", r, unit="profile")
           for r in rows[:12]]
    out.append(_row("stages.crawl_own_share_pct",
                    {"own_share_pct": crawl_share, "n_top": min(12, len(rows))},
                    unit="%"))
    out.append(_row("stages.total_ms", {"cum_ms": round(total * 1000, 2)}))
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--smoke", action="store_true", help="3 reps, ~6s CPU")
    parser.add_argument("--reps", type=int, help="override the rep count")
    args = parser.parse_args(argv)
    reps = args.reps or (3 if args.smoke else 7)
    pages = corpus_pages()
    if not pages:
        raise SystemExit("no corpus pages: set CRAWL_CORPUS_DIR or ~/crawl-corpus")
    page_name, page_path, page_bytes = pages[0]
    body = page_path.read_bytes()
    url = f"https://example.test/{page_name}"

    cmd = cli_argv()
    cli = [_subprocess_ms(cmd) for _ in range(reps)]
    import_cmd = [sys.executable, "-c",
                  "import time; t=time.perf_counter(); import crawl; "
                  "print((time.perf_counter()-t)*1000)"]
    import_ms = [float(_subprocess_stdout(import_cmd).strip()) for _ in range(reps)]

    from crawl.adapters.extract import TrafilaturaExtractPort
    port = TrafilaturaExtractPort()
    for _ in range(30):  # warm; warm samples are the repeats after this
        port.extract(body, url)
    cold, warm = [], []
    for _ in range(reps):
        out = _subprocess_stdout([sys.executable, "-c", COLD_SCRIPT,
                                  str(page_path), page_name])
        cold.append(float(out.strip()))
        t = time.perf_counter()
        port.extract(body, url)
        warm.append((time.perf_counter() - t) * 1000)

    rows = [
        _row("cli_startup", harness.stats(cli), cmd=" ".join(cmd)),
        _row("import_time", harness.stats(import_ms)),
        _row("extract_cold", harness.stats(cold),
             mode="fresh interpreter, first extraction"),
        _row("extract_warm", harness.stats(warm),
             mode="in-process, repeats 31+ after 30 warmups"),
        _row("extract_cold_warm_paired", harness.paired_a_b(cold, warm),
             unit="ms delta"),
        _row("ttfb", harness.stats(measure_ttfb(page_path, reps))),
    ]
    rows += stage_profile(port, body, url, page_name)
    out = harness.record("perf_latency", rows, {
        "sha": _sha(), "python": sys.version.split()[0], "smoke": args.smoke,
        "reps": reps, "page": page_name, "page_bytes": page_bytes,
        "corpus": str(Path(os.environ.get("CRAWL_CORPUS_DIR")
                           or (Path.home() / "crawl-corpus"))),
        "thermal": THERMAL_NOTE,
        "pairing": "cold/warm interleaved ABBA rounds; deltas via paired_a_b",
    })
    print(f"perf_latency: {len(rows)} rows, reps={reps}, {out}")
    return 0
