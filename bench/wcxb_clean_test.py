"""Score the shipped crawl engine on WCXB test pages that do not appear in dev.

The WCXB test split shares pages with dev; those rows reward any config tuned
on dev. This script removes them by content hash and scores the remainder with
the dataset's unmodified evaluate.py, in a scratch tree (never writes into the
dataset). The test split has no markdown ground truth, so only text is scored.

Usage:
    python bench/wcxb_clean_test.py            # dataset at ~/datasets/wcxb
    CRAWL_WCXB_DIR=/path python bench/wcxb_clean_test.py

Needs the crawl venv on sys.path (run from a checkout with the project
installed). Prints the per-metric evaluate.py output; paste it into the
results artifact you commit.
"""
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import warnings
from pathlib import Path

BASE = Path(os.environ.get("CRAWL_WCXB_DIR", "~/datasets/wcxb")).expanduser()
DEV = BASE / "dev"
TEST = BASE / "test"


def html_sha(path: Path) -> str:
    return hashlib.sha256(gzip.decompress(path.read_bytes())).hexdigest()


def extract(html_path: Path, url: str) -> str:
    from crawl.adapters.extract import TrafilaturaExtractPort
    from crawl.pipeline import _extract_body

    body = gzip.decompress(html_path.read_bytes())
    record = TrafilaturaExtractPort().extract(_extract_body(body), url)
    return record.text or ""


def main() -> None:
    dev_hashes = {html_sha(p) for p in (DEV / "html").glob("*.html.gz")}
    test_pages = sorted((TEST / "html").glob("*.html.gz"))
    clean_ids, overlap = [], 0
    for p in test_pages:
        pid = p.stem.removesuffix(".html")
        if html_sha(p) in dev_hashes:
            overlap += 1
        else:
            clean_ids.append(pid)
    print(f"test={len(test_pages)} overlap_with_dev={overlap} clean={len(clean_ids)}", flush=True)

    results, failed = {}, []
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for n, pid in enumerate(clean_ids, 1):
            gt = json.loads((TEST / "ground-truth" / f"{pid}.json").read_text())
            try:
                results[pid] = extract(TEST / "html" / f"{pid}.html.gz", gt.get("url") or "")
            except Exception as exc:  # noqa: BLE001 - record the failure, do not abort
                failed.append(pid)
                print(f"  {pid}: {type(exc).__name__}: {exc}", file=sys.stderr)
                results[pid] = ""

    eval_src = (BASE / "evaluate.py").read_bytes()
    eval_sha = hashlib.sha256(eval_src).hexdigest()
    tree = Path(tempfile.mkdtemp(prefix="wcxb-clean-"))
    try:
        (tree / "evaluate.py").write_bytes(eval_src)
        (tree / "test" / "ground-truth").mkdir(parents=True)
        for pid in clean_ids:
            (tree / "test" / "ground-truth" / f"{pid}.json").write_bytes(
                (TEST / "ground-truth" / f"{pid}.json").read_bytes()
            )
        results_path = tree / "results.json"
        results_path.write_text(json.dumps(results))
        proc = subprocess.run(
            [sys.executable, str(tree / "evaluate.py"), "--split", "test",
             "--results", str(results_path), "--per-type"],
            capture_output=True, text=True, timeout=900,
        )
        print(proc.stdout)
        if proc.returncode != 0:
            print(proc.stderr, file=sys.stderr)
            raise SystemExit(f"evaluate.py failed (exit {proc.returncode})")
    finally:
        shutil.rmtree(tree, ignore_errors=True)
    print(f"pages_failed={len(failed)} evaluate_py_sha256={eval_sha}")
    print("Record this output as bench/results/<date>-wcxb-clean-test.json alongside the command.")


if __name__ == "__main__":
    main()
