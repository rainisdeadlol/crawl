"""quality_wcxb: text/markdown F1 on WCXB dev, scored by the dataset's own evaluate.py.

Extraction runs through the production port (crawl.adapters.extract.
TrafilaturaExtractPort) on dev HTML snapshots, exactly as crawl.pipeline does:
_extract_body() then port.extract(body, url).

Scoring runs the dataset's evaluate.py as an UNMODIFIED subprocess (sha256
verified against the original) with its README invocation:
    python evaluate.py --split dev --results <json> --per-type
Markdown F1 uses the same evaluate.py and the same token metric over GT
main_content_markdown: the scratch copy swaps ground_truth.main_content for
main_content_markdown, the dataset files are never touched.

--smoke   first 100 dev pages only (the full 1497 run is the parent's)
default   full dev split
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import warnings
from datetime import UTC, datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(HERE.parent))  # run_suite.py imports suites.<name>

import harness  # noqa: E402  (only on sys.path after the two inserts above)

EVALUATE_SRC = Path("~/datasets/wcxb/evaluate.py").expanduser()
DEV = Path("~/datasets/wcxb/dev").expanduser()
TYPES = ("article", "forum", "product", "collection", "listing", "documentation", "service")
SMOKE_PAGES = 100


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _extract(html_path: Path, url: str) -> dict[str, str]:
    """Production path: _extract_body then the trafilatura port, no CLI involved."""
    from crawl.adapters.extract import TrafilaturaExtractPort
    from crawl.pipeline import _extract_body

    with gzip.open(html_path, "rb") as fh:
        body = fh.read()
    record = TrafilaturaExtractPort().extract(_extract_body(body), url)
    return {"text": record.text or "", "markdown": record.markdown or ""}


def _prepare_tree(gt_ids: list[str], results: dict[str, str], content_field: str, sha: str) -> tuple[Path, Path]:
    """Scratch tree: unmodified evaluate.py + GT subset (main_content swapped for markdown)."""
    tree = Path(tempfile.mkdtemp(prefix="wcxb-eval-"))
    (tree / "evaluate.py").write_bytes(EVALUATE_SRC.read_bytes())
    if _sha256(tree / "evaluate.py") != sha:
        raise SystemExit("evaluate.py copy failed sha256 verification")
    (tree / "dev" / "ground-truth").mkdir(parents=True)
    for page_id in gt_ids:
        gt = json.loads((DEV / "ground-truth" / f"{page_id}.json").read_text())
        gt["ground_truth"]["main_content"] = gt["ground_truth"].get(content_field) or ""
        (tree / "dev" / "ground-truth" / f"{page_id}.json").write_text(json.dumps(gt))
    results_path = tree / f"results-{content_field}.json"
    results_path.write_text(json.dumps(results))
    return tree, results_path


def _score(tree: Path, results_path: Path) -> str:
    proc = subprocess.run(
        [sys.executable, str(tree / "evaluate.py"), "--split", "dev",
         "--results", str(results_path), "--per-type"],
        capture_output=True, text=True, timeout=600,
    )
    if proc.returncode != 0:
        raise SystemExit(f"evaluate.py failed (exit {proc.returncode}):\n{proc.stdout}\n{proc.stderr}")
    return proc.stdout


def _parse(out: str) -> dict:
    def grab(pattern: str, label: str) -> float:
        m = re.search(pattern, out, re.M)
        if not m:
            raise SystemExit(f"evaluate.py output missing {label!r} line; cannot score:\n{out[-2000:]}")
        return float(m.group(1))

    def grab_int(pattern: str, label: str) -> int:
        m = re.search(pattern, out, re.M)
        if not m:
            raise SystemExit(f"evaluate.py output missing {label!r} line; cannot score:\n{out[-2000:]}")
        return int(m.group(1))

    parsed = {
        "gt_pages": grab_int(r"Loaded (\d+) ground truth files", "Loaded GT line"),
        "pred_pages": grab_int(r"Loaded (\d+) predictions", "Loaded predictions line"),
        "scored_pages": grab_int(r"Overall \((\d+) pages\)", "Overall line"),
        "precision": grab(r"^  Precision:\s+([\d.]+)$", "Precision"),
        "recall": grab(r"^  Recall:\s+([\d.]+)$", "Recall"),
        "f1": grab(r"^  F1:\s+([\d.]+)$", "F1"),
        "with_snippets": grab(r"^  With snippets:\s+([\d.]+)%$", "With snippets"),
        "without_snippets": grab(r"^  Without snippets:\s+([\d.]+)% \(lower is better\)$", "Without snippets"),
        "per_type": {},
    }
    for m in re.finditer(
        rf"^  ({'|'.join(TYPES)})\s+(\d+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s*$", out, re.M
    ):
        parsed["per_type"][m.group(1)] = {
            "n": int(m.group(2)),
            "f1": float(m.group(3)),
            "precision": float(m.group(4)),
            "recall": float(m.group(5)),
        }
    return parsed


def main(argv: list[str]) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--smoke", action="store_true", help="first 100 dev pages only")
    args = parser.parse_args(argv)

    gt_ids = sorted(p.stem for p in (DEV / "ground-truth").glob("*.json"))
    if args.smoke:
        gt_ids = gt_ids[:SMOKE_PAGES]
    urls = {
        page_id: (json.loads((DEV / "ground-truth" / f"{page_id}.json").read_text()).get("url") or "")
        for page_id in gt_ids
    }

    text_results: dict[str, str] = {}
    md_results: dict[str, str] = {}
    failed: list[str] = []
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for n, page_id in enumerate(gt_ids, 1):
            try:
                out = _extract(DEV / "html" / f"{page_id}.html.gz", urls[page_id])
            except Exception as exc:  # noqa: BLE001 - record the failure, do not abort the run
                failed.append(f"{page_id}: {type(exc).__name__}: {exc}")
                out = {"text": "", "markdown": ""}
                print(f"  page {page_id}: {type(exc).__name__}: {exc}", file=sys.stderr)
            text_results[page_id] = out["text"]
            md_results[page_id] = out["markdown"]
            if n % 50 == 0:
                print(f"  extracted {n}/{len(gt_ids)}", file=sys.stderr)

    sha = _sha256(EVALUATE_SRC)
    runs: dict[str, dict] = {}
    summary_parts = [
        f"quality_wcxb {datetime.now(UTC).isoformat()} pages={len(gt_ids)}", ""
    ]
    for content_field, results in (("main_content", text_results), ("main_content_markdown", md_results)):
        tree, results_path = _prepare_tree(gt_ids, results, content_field, sha)
        try:
            out = _score(tree, results_path)
        finally:
            shutil.rmtree(tree, ignore_errors=True)
        runs[content_field] = _parse(out)
        summary_parts.append(f"=== evaluate.py --split dev --results <{content_field}.json> --per-type ===")
        summary_parts.append(out.rstrip())

    n = len(gt_ids)
    subset = "smoke-100" if args.smoke else "dev-1497"
    rows = []
    for content_field, label in (("main_content", "text"), ("main_content_markdown", "markdown")):
        run = runs[content_field]
        for metric in ("f1", "precision", "recall", "with_snippets", "without_snippets"):
            value = run[metric]
            if metric in ("with_snippets", "without_snippets"):
                value = value / 100.0  # evaluate.py prints percentages
            rows.append(
                {
                    "metric": f"{label}_{metric}",
                    "value": value,
                    "n": run["scored_pages"],
                    "dataset": "WCXB-dev",
                    "pages": n,
                    "subset": subset,
                    "gt_field": content_field,
                    "tool": "evaluate.py (unmodified, sha256 verified)",
                }
            )
        for page_type, vals in run["per_type"].items():
            rows.append(
                {
                    "metric": f"{label}_f1",
                    "page_type": page_type,
                    "value": vals["f1"],
                    "n": vals["n"],
                    "dataset": "WCXB-dev",
                    "pages": n,
                    "subset": subset,
                    "gt_field": content_field,
                    "tool": "evaluate.py (unmodified, sha256 verified)",
                }
            )

    out_path = harness.record(
        "quality_wcxb",
        rows,
        {
            "dataset": "WCXB-dev",
            "pages": n,
            "subset": subset,
            "smoke": "first 100 dev pages by id" if args.smoke else "full dev split",
            "command": f"{sys.executable} evaluate.py --split dev --results <results.json> --per-type",
            "evaluate_py_sha256": sha,
            "python": sys.executable,
            "extraction": "crawl.adapters.extract.TrafilaturaExtractPort on "
            "crawl.pipeline._extract_body(body), url from GT",
            "markdown_scoring": "evaluate.py over GT main_content_markdown (scratch copy only)",
            "pages_failed": len(failed),
            "thermal": "EC-clamped i5-8350U: absolute numbers inflated ~2.4-4x; paired A/B only",
        },
    )
    out_path.with_suffix(".summary.txt").write_text("\n".join(summary_parts) + "\n")

    print(
        f"quality_wcxb text F1={runs['main_content']['f1']:.4f} "
        f"markdown F1={runs['main_content_markdown']['f1']:.4f} n={n} dataset=WCXB-dev subset={subset}"
    )
    if failed:
        print(f"pages_failed={len(failed)} (see {out_path})")


if __name__ == "__main__":
    main(sys.argv[1:])
