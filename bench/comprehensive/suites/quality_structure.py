"""Stage 4.3 / quality_structure: table + heading preservation on structure fixtures.

Extracts the 7 committed fixtures (5 seeded HTML pages with known table dims and
h1-h4 hierarchies, 2 minimal DOCX packages) through the production dispatch
(crawl.pipeline._extract_port_for) and compares the extracted structure against
bench/comprehensive/fixtures/MANIFEST-structure.json.

PDF: code path exists (crawl/adapters/pdf.py) but reportlab is absent from the
venv, so no PDF fixtures were generated; recorded as blocked with the missing
dep named, never as zero.
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import harness  # noqa: E402

from crawl.pipeline import _extract_port_for  # noqa: E402
from crawl.schema import ExtractRecord  # noqa: E402

HERE = Path(__file__).resolve().parents[3]
FIX = HERE / "bench" / "comprehensive" / "fixtures"
MANIFEST = FIX / "MANIFEST-structure.json"


def load_manifest() -> dict:
    return json.loads(MANIFEST.read_text())


def _table_dims(record: ExtractRecord) -> list[list[int]]:
    out = []
    for table in record.tables:
        rows = table.get("rows") or []
        out.append([len(rows), len(rows[0]) if rows else 0])
    return out


def _heading_pairs(record: ExtractRecord) -> list[list]:
    return [[b["level"], b["text"]] for b in record.blocks if b.get("kind") == "heading"]


def compare_html(expected: dict, record: ExtractRecord) -> dict:
    """Pure comparison of one HTML fixture against its manifest entry."""
    got_t, exp_t = _table_dims(record), expected["tables"]
    got_h, exp_h = _heading_pairs(record), [list(h) for h in expected["headings"]]
    matched_t = sum(1 for a, b in zip(got_t, exp_t) if a == b)
    matched_h = sum(1 for a, b in zip(got_h, exp_h) if a == b)
    total = len(exp_t) + len(exp_h)
    return {
        "tables_expected": len(exp_t),
        "tables_matched": matched_t,
        "headings_expected": len(exp_h),
        "headings_matched": matched_h,
        "accuracy": (matched_t + matched_h) / total if total else 1.0,
        "got_tables": got_t,
        "got_headings": got_h,
    }


def compare_docx(expected: dict, record: ExtractRecord) -> dict:
    """Pure comparison of one DOCX fixture against its manifest entry."""
    expected_p = expected["paragraphs"]
    got_lines = [line for line in record.text.splitlines() if line]
    matched = sum(1 for p in expected_p if p in got_lines)
    return {
        "paragraphs_expected": len(expected_p),
        "paragraphs_matched": matched,
        "accuracy": matched / len(expected_p) if expected_p else 1.0,
        "got_paragraphs": got_lines,
    }


def _pdf_blocked_row() -> dict:
    return {
        "fixture": "pdf-fixtures",
        "kind": "pdf",
        "status": "blocked",
        "blocker": "reportlab missing from ~/crawl/.venv (fixture generator dep; none of pypdfium2/pdfplumber can write PDFs)",
        "code_path": "crawl/adapters/pdf.py",
        "runtime_deps_present": ["pypdfium2", "pdfplumber"],
    }


def run() -> list[dict]:
    manifest = load_manifest()
    rows: list[dict] = []
    for name in sorted(manifest["files"]):
        meta = manifest["files"][name]
        body = (FIX / "structure" / name).read_bytes()
        t0 = time.perf_counter()
        record = _extract_port_for(body, "").extract(body, f"https://structure.local/{name}")
        elapsed_ms = (time.perf_counter() - t0) * 1000
        if meta["kind"] == "html":
            res = compare_html(meta, record)
        else:
            res = compare_docx(meta, record)
        rows.append({
            "fixture": name,
            "kind": meta["kind"],
            "latency_ms": round(elapsed_ms, 2),
            **res,
            "ok": res["accuracy"] == 1.0,
        })
    rows.append(_pdf_blocked_row())
    return rows


def main(argv: list[str]) -> int:
    if "--smoke" not in argv and "--full" not in argv:
        print("usage: quality_structure.py --smoke | --full")
        return 2
    rows = run()
    meta = {
        "tier": "full" if "--full" in argv else "smoke",
        "fixture_manifest": "bench/comprehensive/fixtures/MANIFEST-structure.json",
        "manifest_sha256": hashlib.sha256(MANIFEST.read_bytes()).hexdigest(),
        "extraction_api": "crawl.pipeline._extract_port_for",
        "pdf_status": "blocked: reportlab missing",
    }
    harness.record("quality_structure", rows, meta)
    n_html = sum(1 for r in rows if r["kind"] == "html")
    ok = sum(1 for r in rows if r.get("ok") and r["kind"] == "html")
    print(f"structure fidelity: {ok}/{n_html} html fixtures perfect; pdf: blocked (reportlab)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
