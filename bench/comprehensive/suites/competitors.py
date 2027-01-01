"""competitors: identical inputs, interleaved arms, same window.

For each corpus page: the /crawl arm runs in-process (main venv), then ONE
comp-venv subprocess runs trafilatura + readability + newspaper + bs4
heuristic on the same bytes. Page-level interleaving shares the thermal
window. F1 against WCXB ground truth is wired at drain; until then it is
recorded as a pending row, never a zero.

Headline rule: /crawl arm runs VANILLA (no CRAWL_RS_TRAF, no infra env).
--smoke: 25 pages.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import harness

REPO = Path(__file__).resolve().parents[3]
COMP_PY = Path.home() / "crawl-comp-venv" / "bin" / "python"

COMP_SCRIPT = r'''
import json, sys, time
from bs4 import BeautifulSoup
import trafilatura
from readability import Document

def bs4_largest_block(html):
    soup = BeautifulSoup(html, "lxml")
    best, best_text = None, ""
    for tag in soup.find_all(["article", "section", "div", "main", "body"]):
        text = tag.get_text(" ", strip=True)
        if len(text) > len(best_text):
            best, best_text = tag, text
    return best_text if best is not None else soup.get_text(" ", strip=True)

def newspaper_text(html):
    try:
        from newspaper import Article
        a = Article("https://comp.test/x")
        a.download(input_html=html)
        a.parse()
        return a.text or ""
    except Exception:
        return ""

def readability_text(html):
    try:
        return BeautifulSoup(Document(html).summary(), "lxml").get_text(" ", strip=True)
    except Exception:
        return ""

url, path = sys.argv[1], sys.argv[2]
html = open(path, "rb").read().decode("utf-8", errors="replace")
out = {}
for name, fn in [
    ("trafilatura", lambda: trafilatura.extract(html) or ""),
    ("readability", lambda: readability_text(html)),
    ("newspaper", lambda: newspaper_text(html)),
    ("bs4-heuristic", lambda: bs4_largest_block(html)),
]:
    t = time.perf_counter()
    try:
        text = fn()
        err = ""
    except Exception as e:
        text, err = "", type(e).__name__
    out[name] = {"ms": round((time.perf_counter() - t) * 1000, 1),
                 "chars": len(text or ""), "err": err}
print(json.dumps(out))
'''


def corpus_pages(limit):
    root = Path(os.environ.get("CRAWL_CORPUS_DIR") or (Path.home() / "crawl-corpus"))
    manifest = json.loads((root / "MANIFEST.json").read_text())
    return sorted(root / name for name in manifest["files"])[:limit]


def summarize(per_extractor):
    """Aggregate rows -> per-extractor success rate + latency stats."""
    out = {}
    for name, samples in per_extractor.items():
        oks = [s for s in samples if s["chars"] > 0 and not s["err"]]
        lats = [s["ms"] for s in samples]
        out[name] = {
            "success_rate": round(len(oks) / len(samples), 3) if samples else 0.0,
            "latency": harness.stats(lats),
            "f1": "needs-WCXB-comparator",  # pending: wired at drain, never a zero
        }
    return out


def main(args):
    smoke = "--smoke" in args
    pages = corpus_pages(25 if smoke else 200)
    from crawl.adapters.extract import TrafilaturaExtractPort
    port = TrafilaturaExtractPort()
    per = {n: [] for n in ["crawl", "trafilatura", "readability", "newspaper",
                           "bs4-heuristic"]}
    for page in pages:
        body = page.read_bytes()
        t = time.perf_counter()
        rec = port.extract(body, f"https://comp.test/{page.name}")
        per["crawl"].append({"ms": round((time.perf_counter() - t) * 1000, 1),
                             "chars": len(rec.text or ""), "err": ""})
        proc = subprocess.run(
            [str(COMP_PY), "-c", COMP_SCRIPT,
             f"https://comp.test/{page.name}", str(page)],
            capture_output=True, text=True, timeout=120)
        for name, sample in json.loads(proc.stdout).items():
            per[name].append(sample)
    rows = [{"extractor": n, **s} for n, s in summarize(per).items()]
    harness.record("competitors", rows,
                   {"pages": len(pages), "smoke": smoke,
                    "crawl_arm": "vanilla", "thermal": "interleaved same-window"})
    for r in rows:
        print(f"{r['extractor']}: success={r['success_rate']} "
              f"median={r['latency']['median']}ms f1={r['f1']}")


if __name__ == "__main__":
    main(sys.argv[1:])
