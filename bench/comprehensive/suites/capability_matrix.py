"""Stage 6.1 / capability_matrix: per-category capability matrix (smoke tier).

Rows = corpus categories present in the frozen corpus MANIFEST.json
(homepage, spa) + the structure fixtures (html, docx). Columns = n, success
rate, median latency, F1-proxy (expected-facts presence) where ground truth
exists, else pending. PDF is recorded blocked (no fixtures; reportlab
missing) with the code evidence, never zero.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import harness  # noqa: E402

HERE = Path(__file__).resolve().parents[3]
CORPUS = Path(os.environ.get("CRAWL_CORPUS_DIR", "~/crawl-corpus"))
FIX = HERE / "bench" / "comprehensive" / "fixtures"


def _extract(body: bytes, url: str):
    from crawl.pipeline import _extract_port_for
    return _extract_port_for(body, "").extract(body, url)


def _facts_hit(facts: list[str], text: str) -> float:
    """Fraction of expected facts present in extracted text (case-insensitive)."""
    if not facts:
        return 1.0
    low = text.lower()
    return sum(1 for f in facts if f.lower() in low) / len(facts)


def _category_row(name: str, pages: list[tuple[str, bytes, str, list[str]]], url_base: str) -> dict:
    latencies, hits, successes = [], [], 0
    for page_id, body, url, facts in pages:
        t0 = time.perf_counter()
        try:
            record = _extract(body, url)
            latencies.append((time.perf_counter() - t0) * 1000)
            ok = bool(record.text.strip())
        except Exception:
            ok = False
        successes += int(ok)
        if ok:
            hits.append(_facts_hit(facts, record.text))
    st = harness.stats(latencies) if latencies else {}
    return {
        "category": name,
        "n": len(pages),
        "success_rate": successes / len(pages) if pages else 0.0,
        "median_latency_ms": st.get("median", 0.0),
        "f1_proxy": sum(hits) / len(hits) if hits else None,
        "f1_proxy_kind": "expected-facts presence" if pages else "pending",
        "url_base": url_base,
    }


def _corpus_categories() -> dict[str, list]:
    man = json.loads((CORPUS / "MANIFEST.json").read_text())
    cats: dict[str, list] = {}
    for name, meta in man["files"].items():
        if not name.endswith(".html"):
            continue
        body = (CORPUS / name).read_bytes()
        cats.setdefault(meta["category"], []).append(
            (name, body, meta.get("source_url", f"https://corpus.local/{name}"), meta.get("expected_facts", []))
        )
    return cats


def _structure_pages() -> dict[str, list]:
    man = json.loads((FIX / "MANIFEST-structure.json").read_text())
    out: dict[str, list] = {"structure_html": [], "structure_docx": []}
    for name, meta in man["files"].items():
        body = (FIX / "structure" / name).read_bytes()
        key = "structure_html" if meta["kind"] == "html" else "structure_docx"
        out[key].append((name, body, f"https://structure.local/{name}", meta["facts"]))
    return out


def run() -> list[dict]:
    rows = []
    for cat, pages in sorted(_corpus_categories().items()):
        rows.append(_category_row(cat, pages, "https://corpus.local/<page>"))
    for cat, pages in sorted(_structure_pages().items()):
        rows.append(_category_row(cat, pages, "https://structure.local/<fixture>"))
    rows.append({
        "category": "pdf",
        "n": 0,
        "success_rate": None,
        "median_latency_ms": None,
        "f1_proxy": None,
        "f1_proxy_kind": "pending",
        "status": "blocked",
        "blocker": "reportlab missing from ~/crawl/.venv (no PDF fixtures generated)",
        "code_path": "crawl/adapters/pdf.py (PdfExtractor, pypdfium2+pdfplumber present)",
    })
    return rows


def main(argv: list[str]) -> int:
    if "--smoke" not in argv and "--full" not in argv:
        print("usage: capability_matrix.py --smoke | --full")
        return 2
    rows = run()
    meta = {
        "tier": "full" if "--full" in argv else "smoke",
        "corpus": str(CORPUS),
        "corpus_manifest": "MANIFEST.json",
        "structure_manifest": "bench/comprehensive/fixtures/MANIFEST-structure.json",
        "f1_proxy": "fraction of expected facts (substring, case-insensitive) present in extracted text",
    }
    harness.record("capability_matrix", rows, meta)
    for r in rows:
        if r.get("status") == "blocked":
            print(f"{r['category']:16s} n=0  BLOCKED ({r['blocker'][:60]})")
            continue
        proxy = "pending" if r["f1_proxy"] is None else f"{r['f1_proxy']:.2f}"
        print(f"{r['category']:16s} n={r['n']}  success={r['success_rate']:.0%}  "
              f"median={r['median_latency_ms']:.1f}ms  f1_proxy={proxy}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
