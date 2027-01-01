"""Arsenal sprint C, part 1: ONE-pass text+markdown PoC (scratch, read-only).

Design question: extract() returns only document.text, but _internal_extraction()
returns the full Document (body tree + raw_text). A monkeypatch captures it
mid-flight, so ONE extract() pass can yield text+markdown. The round-9 merge
failed because text and markdown were derived from DIFFERENT trees (different
include_links/include_comments option sets -> different deletions during
extraction -> different content).

This measures, on the 141 KB fixture and real WCXB dev pages:
  A. baseline:  text from bare_extraction(BARE_KWARGS) + markdown from extract(MD_KWARGS)
  B. one-pass, tree built with BARE_KWARGS (text-faithful), md serialized from it (round-9 merge)
  C. one-pass, tree built with MD_KWARGS (markdown-faithful), text serialized from it
and reports byte-identity of both fields vs baseline + timing.

    .venv/bin/python bench/arsenal_c.py
"""
from __future__ import annotations

import gzip
import hashlib
import sys
import time
from pathlib import Path

BENCH = Path(__file__).resolve().parent
sys.path.insert(0, str(BENCH.parent))

import trafilatura  # noqa: E402
from trafilatura.core import determine_returnstring  # noqa: E402
from trafilatura.settings import Extractor  # noqa: E402

from bench.perf import LARGE, MEDIUM, SMALL  # noqa: E402

BARE_KWARGS = {
    "output_format": "python",
    "include_links": False,
    "include_tables": True,
    "include_comments": True,
    "with_metadata": True,
    "date_extraction_params": {"extensive_search": False, "original_date": True},
}
MD_KWARGS = {
    "output_format": "markdown",
    "include_links": True,
    "include_tables": True,
    "include_comments": False,
}


def sha(s: str) -> str:
    return hashlib.sha1((s or "").encode("utf-8", "replace")).hexdigest()[:12]


def bare_text(doc) -> str:
    """crawl's text contract: body text + comments text (as _merge_comments does)."""
    body = trafilatura.core.xmltotxt(doc.body, False) if doc else ""
    comments = trafilatura.core.xmltotxt(doc.commentsbody, False) if doc else ""
    return body + ("\n" + comments if comments else "")


def md_serialize(doc) -> str:
    """determine_returnstring with markdown options on the captured Document."""
    opts = Extractor(
        output_format="markdown",
        fast=False,
        comments=False,
        links=True,
        tables=True,
        with_metadata=False,
    )
    return determine_returnstring(doc, opts)


def variant_B(html: str) -> tuple[str, str, float]:
    """ONE bare_extraction with the TEXT option set (BARE_KWARGS)."""
    t0 = time.perf_counter()
    doc = trafilatura.bare_extraction(html, fast=len(html) >= 500 * 1024, as_dict=False, **BARE_KWARGS)
    text = bare_text(doc)
    md = md_serialize(doc) if doc is not None else ""
    return text, md, time.perf_counter() - t0


def variant_C(html: str) -> tuple[str, str, float]:
    """ONE bare_extraction with the MARKDOWN option set (links=True, comments=False)."""
    t0 = time.perf_counter()
    doc = trafilatura.bare_extraction(html, fast=len(html) >= 500 * 1024, as_dict=False, **MD_KWARGS)
    text = bare_text(doc)
    md = md_serialize(doc) if doc is not None else ""
    return text, md, time.perf_counter() - t0


def baseline(html: str) -> tuple[str, str, float]:
    """Today's two-pass shape."""
    t0 = time.perf_counter()
    doc = trafilatura.bare_extraction(html, fast=len(html) >= 500 * 1024, as_dict=False, **BARE_KWARGS)
    text = bare_text(doc)
    markdown = trafilatura.extract(html, fast=len(html) >= 500 * 1024, **MD_KWARGS)
    return text, markdown or "", time.perf_counter() - t0


def report(label: str, base: tuple, one: tuple, counts: dict) -> None:
    bt, bm, _ = base
    ot, om, dt = one
    counts["t_diff"] += ot != bt
    counts["m_diff"] += om != bm
    counts["n"] += 1
    print(
        f"  {label:>28} text {'IDENT' if ot == bt else 'DIFF ':<5} ({sha(bt)} vs {sha(ot)})   "
        f"md {'IDENT' if om == bm else 'DIFF ':<5} ({sha(bm)} vs {sha(om)})   "
        f"{dt*1000:7.1f} ms"
    )


def main() -> int:
    print(f"trafilatura {trafilatura.__version__}, python {sys.version.split()[0]}")
    for name, html in (("small", SMALL), ("medium", MEDIUM), ("large", LARGE)):
        base = baseline(html)
        print(f"\n== fixture: {name} ({len(html)} bytes) ==")
        print(f"  baseline two-pass: text {sha(base[0])} md {sha(base[1])}  ({base[2]*1000:.1f} ms)")
        c = {"t_diff": 0, "m_diff": 0, "n": 0}
        report("B: links=False tree, md from it", base, variant_B(html), c)
        report("C: links=True tree, text from it", base, variant_C(html), c)
        print(f"  B matches baseline: text {c['n']-c['t_diff']}/1, md {c['n']-c['m_diff']}/1")

    dev = Path("~/datasets/wcxb/dev/html")
    files = sorted(dev.glob("*.html.gz"))[:24]
    print(f"\n== WCXB dev sample ({len(files)} pages) ==")
    cB = {"t_diff": 0, "m_diff": 0, "n": 0}
    cC = {"t_diff": 0, "m_diff": 0, "n": 0}
    tB = tC = tA = 0.0
    for f in files:
        html = gzip.decompress(f.read_bytes()).decode("utf-8", "replace")
        base = baseline(html)
        report(f"{f.stem} (A vs B)", base, variant_B(html), cB)
        report(f"{f.stem} (A vs C)", base, variant_C(html), cC)
        tA += base[2]
        tB += variant_B(html)[2]
        tC += variant_C(html)[2]
    n = cB["n"]
    print(
        f"\nB (links=False tree): text IDENT {n-cB['t_diff']}/{n}, md IDENT {n-cB['m_diff']}/{n} pages\n"
        f"C (links=True tree):  text IDENT {n-cC['t_diff']}/{n}, md IDENT {n-cC['m_diff']}/{n} pages\n"
        f"timing total: baseline {tA*1000:.0f} ms | B {tB*1000:.0f} ms ({tA/tB:.2f}x) | C {tC*1000:.0f} ms ({tA/tC:.2f}x)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
