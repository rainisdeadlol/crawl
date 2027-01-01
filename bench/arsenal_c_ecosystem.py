"""Sprint C, part 2: extraction ecosystem survey.

Speed on the 141 KB fixture + WCXB-dev-sample fidelity (word F1 vs ground truth,
and vs crawl's current text output) for every candidate core.

    .venv/bin/python bench/arsenal_c_ecosystem.py
"""
from __future__ import annotations

import gzip
import json
import statistics
import sys
import time
from pathlib import Path

BENCH = Path(__file__).resolve().parent
sys.path.insert(0, str(BENCH.parent))

from bench.perf import LARGE  # noqa: E402

html = LARGE
if isinstance(html, bytes):
    html = html.decode("utf-8", "replace")
N = 7  # repetitions


def bench_ms(fn, n=N):
    fn(html)  # warmup
    times = []
    for _ in range(n):
        t0 = time.perf_counter()
        fn(html)
        times.append((time.perf_counter() - t0) * 1000)
    return statistics.median(times)


def mk_text(fn):
    """Wrap an extractor returning (text, md) or text."""
    def run(h: str):
        out = fn(h)
        return out if isinstance(out, str) else out[0]
    return run


def mk_both(fn):
    def run(h: str):
        out = fn(h)
        return out if isinstance(out, tuple) and len(out) == 2 else (out, "")
    return run


candidates = {}

# --- trafilatura 2.4.0 (crawl's current core) ---
import trafilatura  # noqa: E402


def traf_text(h):
    return trafilatura.extract(h, fast=len(h) >= 500 * 1024) or ""

candidates["trafilatura 2.4.0 (Python)"] = (mk_both(traf_text), "Apache-2.0")

# --- rs-trafilatura 0.1.1 (Rust port) ---
import rs_trafilatura  # noqa: E402


def rs_both(h):
    r = rs_trafilatura.extract_bytes(h.encode("utf-8", "replace"), include_links=False, include_comments=False)
    return (r.main_content or "", r.content_markdown or r.main_content or "")

try:
    candidates["rs-trafilatura 0.1.1 (Rust)"] = (mk_both(rs_both), "MIT OR Apache-2.0")
except Exception as e:
    print("rs-trafilatura excluded:", e)

# --- extractous 0.3.0 (Rust: readability/boilerpy/justext bindings) ---
try:
    from extractous import Extractor as XExtractor

    def exo_both(h):
        ex = XExtractor()
        res = ex.extract_bytes_to_string(bytearray(h.encode("utf-8", "replace")))
        txt = res[0] if isinstance(res, tuple) else (res.text or "")
        return (txt or "", txt or "")
    candidates["extractous 0.3.0 (Rust)"] = (mk_both(exo_both), "Apache-2.0")
except Exception as e:
    print("extractous excluded:", e)

# --- readability-lxml 0.9 (trafilatura's bundled fork) ---
try:
    from lxml import html as LH
    from readability.readability import Document as RDoc

    def _rl_text(h):
        d = RDoc(h)
        return "".join(LH.fromstring(d.summary()).itertext())

    def rl_both(h):
        t = _rl_text(h)
        return (t, t)
    candidates["readability-lxml 0.9"] = (mk_both(rl_both), "Apache-2.0")
except Exception as e:
    print("readability-lxml excluded:", e)

# --- justext 5.1.0 ---
try:
    import justext
    from lxml import html as LH

    def jt_both(h):
        LH.fromstring(h)
        paras = justext.justext(h, justext.get_stoplist("English"))
        txt = "\n".join(p.text for p in paras if not p.is_boilerplate)
        return (txt, txt)
    candidates["justext 5.1.0"] = (mk_both(jt_both), "BSD-2-Clause")
except Exception as e:
    print("justext excluded:", e)

# --- boilerpy3 1.0.7 ---
try:
    from boilerpy3 import extractors

    _bp = extractors.ArticleExtractor()
    def bp_both(h):
        t = _bp.get_content(h)
        return (t, t)
    candidates["boilerpy3 1.0.7"] = (mk_both(bp_both), "Apache-2.0")
except Exception as e:
    print("boilerpy3 excluded:", e)

# --- goose3 3.1.22 ---
try:
    from goose3 import Goose

    _g = Goose()
    def gs_both(h):
        a = _g.extract(raw_html=h.encode("utf-8", "replace"))
        return (a.cleaned_text or "", a.cleaned_text or "")
    candidates["goose3 3.1.22"] = (mk_both(gs_both), "Apache-2.0")
except Exception as e:
    print("goose3 excluded:", e)

# --- readabilipy 0.3.0 (Readability.js via jsdom) ---
try:
    import readabilipy

    def rbp_both(h):
        t = readabilipy.simple_json_from_html_string(h, use_readability=True)
        paras = t.get("plain_text") or []
        return ("".join(p["text"] for p in paras), "")
    candidates["readabilipy 0.3.0"] = (mk_both(rbp_both), "MIT")
except Exception as e:
    print("readabilipy excluded:", e)

print(f"{'candidate':38} {'median ms':>10}  {'speedx':>7}  license")
baseline_ms = None
rows = {}
for name, (fn, lic) in candidates.items():
    ms = bench_ms(fn)
    if name.startswith("trafilatura"):
        baseline_ms = ms
    rows[name] = ms
    print(f"{name:38} {ms:10.1f}  {'':7}  {lic}")
print()
if baseline_ms:
    for name, ms in rows.items():
        print(f"  {name:38} {baseline_ms/ms:7.2f}x vs trafilatura")

# --- fidelity on a WCXB dev sample ---
dev = Path("~/datasets/wcxb/dev/html")
gt_dir = Path("~/datasets/wcxb/dev/ground-truth")
files = sorted(dev.glob("*.html.gz"))[:60]
print(f"\n== fidelity sample: {len(files)} WCXB dev pages ==")
sys.path.insert(0, "~/datasets/wcxb")
from evaluate import load_ground_truth, snippet_check, word_f1

gt = load_ground_truth("dev")
results = {name: {} for name in candidates}
texts = {}
for f in files:
    fid = f.stem[: f.stem.rfind(".")]  # strip .html
    h = gzip.decompress(f.read_bytes()).decode("utf-8", "replace")
    texts[fid] = h
    for name, (fn, lic) in candidates.items():
        try:
            out, _ = fn(h)
            results[name][fid] = out
        except Exception:
            results[name][fid] = ""

# crawl's current text output for the same pages (via _trafilatura_surface)
from crawl.adapters.extract import _trafilatura_surface

crawls = {}
for fid, h in texts.items():
    try:
        crawls[fid] = _trafilatura_surface(h).text
    except Exception:
        crawls[fid] = ""
print(f"{'candidate':38} {'F1':>7} {'P':>7} {'R':>7} {'with%':>7} {'without%':>9}")
summary = {}
for name in candidates:
    ps, rs, f1s, ws, wo = [], [], [], [], []
    for fid, g in gt.items():
        if fid not in results[name]:
            continue
        p, r, f1 = word_f1(results[name][fid], g["main_content"])
        ps.append(p)
        rs.append(r)
        f1s.append(f1)
        ws.append(snippet_check(results[name][fid], g["with"]))
        wo.append(snippet_check(results[name][fid], g["without"]))
    if f1s:
        def avg(xs):
            return sum(xs) / len(xs)
        summary[name] = (avg(f1s), avg(ps), avg(rs), avg(ws), avg(wo))
        print(f"{name:38} {avg(f1s):7.4f} {avg(ps):7.4f} {avg(rs):7.4f} {avg(ws):7.1%} {avg(wo):7.1%}")
# crawl champion on the same pages
ps, rs, f1s, ws, wo = [], [], [], [], []
for fid, g in gt.items():
    if fid not in crawls:
        continue
    p, r, f1 = word_f1(crawls[fid], g["main_content"])
    ps.append(p)
    rs.append(r)
    f1s.append(f1)
    ws.append(snippet_check(crawls[fid], g["with"]))
    wo.append(snippet_check(crawls[fid], g["without"]))
if f1s:
    def avg(xs):
        return sum(xs) / len(xs)
    summary["crawl current (champion)"] = (avg(f1s), avg(ps), avg(rs), avg(ws), avg(wo))
    print(f"{'crawl current (champion)':38} {avg(f1s):7.4f} {avg(ps):7.4f} {avg(rs):7.4f} {avg(ws):7.1%} {avg(wo):7.1%}")

out = {"timing_ms_large": rows, "sample_f1": summary, "sample_n": len(files)}
Path(BENCH / "results" / "arsenal-c-ecosystem.json").write_text(json.dumps(out, indent=1))
print("\nwrote bench/results/arsenal-c-ecosystem.json")
