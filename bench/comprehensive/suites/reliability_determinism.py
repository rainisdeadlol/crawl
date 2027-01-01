"""Stage 5.2 / reliability_determinism: cross-process extraction determinism.

Extracts the same smoke page set (first 10 sorted pages of the frozen corpus at
CRAWL_CORPUS_DIR) in 2 SEPARATE subprocess invocations and sha256-hashes each
page's extracted output (canonical: title|text|markdown|tables). Any differing
page id is recorded as a nondeterminism finding, never silently dropped.

Also cross-checks the warroom history same_sha flag (latest bench/results/
history.jsonl entry) in meta: warroom compares digests across commits on its
own sample; this suite compares across processes on the frozen corpus.

Worker mode: reliability_determinism.py --worker <page_id> (spawned by main).
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import harness  # noqa: E402

HERE = Path(__file__).resolve().parents[3]
CORPUS = Path(os.environ.get("CRAWL_CORPUS_DIR", "~/crawl-corpus"))
N_PAGES = 10
N_RUNS = 2
HISTORY = HERE / "bench" / "results" / "history.jsonl"


def page_ids() -> list[str]:
    """Deterministic page set: corpus pages first, WCXB dev pages fill the rest."""
    files = sorted(p.stem for p in CORPUS.glob("*.html"))
    wanted = N_PAGES - len(files)
    if wanted > 0:
        files += [f"wcxb:{p.name[:-len('.html.gz')]}" for p in harness.wcxb_pages(wanted)]
    if len(files) < N_PAGES:
        raise SystemExit(f"corpus+wcxb have only {len(files)} pages, need {N_PAGES}")
    return files[:N_PAGES]


def extract_sha(page_id: str) -> str:
    if page_id.startswith("wcxb:"):
        stem = page_id.split(":", 1)[1]
        path = harness.WCXB_HTML / f"{stem}.html.gz"
        url = f"https://wcxb.local/{stem}.html"
    else:
        path = CORPUS / f"{page_id}.html"
        url = f"https://corpus.local/{page_id}.html"
    body = harness.read_page_bytes(path)
    from crawl.pipeline import _extract_port_for
    record = _extract_port_for(body, "").extract(body, url)
    canonical = "\x1f".join([
        record.title,
        record.text,
        record.markdown,
        json.dumps(record.tables, sort_keys=True, default=str),
    ])
    return hashlib.sha256(canonical.encode()).hexdigest()


def worker_main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: reliability_determinism.py --worker <page_id>")
        return 2
    try:
        print(extract_sha(argv[0]))
        return 0
    except Exception as exc:  # a worker failure is a finding, not a crash
        print(f"ERROR: {type(exc).__name__}: {exc}")
        return 1


def _warroom_crosscheck() -> dict:
    if not HISTORY.exists():
        return {"history_present": False}
    last = json.loads(HISTORY.read_text().strip().splitlines()[-1])
    return {
        "history_present": True,
        "warroom_same_sha": last.get("same_sha"),
        "warroom_digest_drift_pages": last.get("digest_drift_pages"),
        "warroom_sha": last.get("sha"),
    }


def run() -> list[dict]:
    pages = page_ids()
    rows: list[dict] = []
    runs: list[dict[str, str | None]] = [{} for _ in range(N_RUNS)]
    for run_i in range(N_RUNS):
        for page_id in pages:
            try:
                proc = subprocess.run(
                    [sys.executable, str(Path(__file__).resolve()), "--worker", page_id],
                    capture_output=True, text=True, timeout=300,
                )
            except subprocess.TimeoutExpired:
                runs[run_i][page_id] = None
                rows.append({"page": page_id, "run": run_i, "error": "timeout"})
                continue
            out = proc.stdout.strip().splitlines()
            sha = out[-1] if out and proc.returncode == 0 and len(out[-1]) == 64 else None
            runs[run_i][page_id] = sha
            if proc.returncode != 0:
                rows.append({"page": page_id, "run": run_i, "error": " | ".join(out or [proc.stderr.strip()])})
    worker_failed = [p for p in pages if any(runs[k][p] is None for k in range(N_RUNS))]
    mismatches = [
        p for p in pages
        if p not in worker_failed and len({runs[k][p] for k in range(N_RUNS)}) > 1
    ]
    rows.append({
        "metric": "determinism",
        "n": len(pages),
        "deterministic": len(pages) - len(mismatches) - len(worker_failed),
        "total": len(pages),
        "mismatches": mismatches,
        "worker_failed": worker_failed,
        "invocations": N_RUNS,
        "compared": f"all {N_RUNS} invocations pairwise",
        "sha_kind": "sha256(title|text|markdown|tables)",
    })
    for p in pages:
        row = {f"sha_run{k + 1}": runs[k][p] for k in range(N_RUNS)}
        row.update({"page": p, "match": len({runs[k][p] for k in range(N_RUNS)}) == 1})
        rows.append(row)
    return rows


def main(argv: list[str]) -> int:
    global N_PAGES, N_RUNS
    if "--worker" in argv:
        return worker_main([a for a in argv if a != "--worker"])
    full = "--full" in argv
    if full:
        N_PAGES, N_RUNS = 50, 3
    if "--smoke" not in argv and not full:
        print("usage: reliability_determinism.py --smoke | --full | --worker <page_id>")
        return 2
    rows = run()
    det = next(r for r in rows if r.get("metric") == "determinism")
    meta = {
        "tier": "full" if full else "smoke",
        "corpus": str(CORPUS),
        "page_set": [r["page"] for r in rows if "sha_run1" in r],
        "sha_kind": "sha256(title|text|markdown|tables)",
        **_warroom_crosscheck(),
    }
    harness.record("reliability_determinism", rows, meta)
    print(f"determinism: {det['deterministic']}/{det['total']} pages identical across {N_RUNS} processes"
          + (f"; mismatches: {det['mismatches']}" if det["mismatches"] else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
