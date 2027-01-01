"""quality_metadata: metadata field accuracy on WCXB dev pages.

Scores the production extraction port's title/author/date/description/
language/JSON-LD/OpenGraph output against hand-labeled ground truth.

--smoke   score the first 30 dev pages (0001..0030), the pages labeled in
          bench/comprehensive/quality_metadata-GROUND-TRUTH.md
default   score every page the ground-truth file labels (extend the file to
          extend the metric)

Every row is marked PRELIMINARY: 30 hand labels on one thermal-clamped box,
labeling rules documented in the ground-truth file header.
"""
from __future__ import annotations

import argparse
import gzip
import json
import re
import sys
import warnings
from datetime import date as date_cls
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(HERE.parent))  # run_suite.py imports suites.<name>

import harness  # noqa: E402  (only on sys.path after the two inserts above)

GT_FILE = HERE.parent / "quality_metadata-GROUND-TRUTH.md"
DEV = Path("~/datasets/wcxb/dev")

FIELDS = ("title", "author", "date", "description", "language", "json_ld", "opengraph")
SMOKE_PAGES = 30

_DATE_FORMATS = ("%Y/%m/%d", "%d %b %Y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y", "%m/%d/%Y")


def normalize_date(value) -> str:
    """ISO date (YYYY-MM-DD), or '' for anything that is not a real date."""
    text = (value or "").strip()
    if not text:
        return ""
    iso = text[:10]
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", iso):
        try:
            return date_cls.fromisoformat(iso).isoformat()
        except ValueError:
            return ""
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    return ""


def normalize_lang(value) -> str:
    """First ISO 639-1 code of a declared language, '' when there is none."""
    text = (value or "").strip()
    if not text:
        return ""
    for part in re.split(r"[\s,;]+", text):
        code = re.split(r"[-_]", part, maxsplit=1)[0].lower()
        if len(code) == 2 and code.isascii() and code.isalpha():
            return code
    return ""


def normalize_text(value) -> str:
    return " ".join(str(value or "").split()).casefold()


def _field_matches(field: str, label: str, value) -> bool:
    if field in ("title", "author", "description"):
        return normalize_text(label) == normalize_text(value)
    if field == "date":
        return normalize_date(label) == normalize_date(value)
    if field == "language":
        return normalize_lang(label) == normalize_lang(value)
    # json_ld / opengraph are presence flags on both sides
    return (label or "").strip().lower() == ("yes" if value else "no")


def load_labels(path: Path) -> dict[str, dict[str, str]]:
    """Parse the one-table-per-field markdown ground truth into {field: {id: label}}."""
    labels: dict[str, dict[str, str]] = {f: {} for f in FIELDS}
    current: str | None = None
    for line in path.read_text().splitlines():
        if line.startswith("## "):
            name = line[3:].strip()
            current = name if name in FIELDS else None
            continue
        if current is None or not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 2 or cells[0] in ("page", "---"):
            continue
        labels[current][cells[0]] = cells[1]
    return labels


def _extract_page(html_path: Path, url: str) -> dict:
    """Run the production extraction port over one snapshot (production path)."""
    from crawl.adapters.extract import TrafilaturaExtractPort
    from crawl.pipeline import _extract_body

    with gzip.open(html_path, "rb") as fh:
        body = fh.read()
    record = TrafilaturaExtractPort().extract(_extract_body(body), url)
    return {
        "title": record.title,
        "author": record.fields.get("author") or record.metadata.get("author") or "",
        "date": record.fields.get("date") or record.metadata.get("article_published_time") or "",
        # label rule prefers meta[name=description]; excerpt is trafilatura's
        # og-preferred view, so it only fills the gap
        "description": record.metadata.get("description") or record.fields.get("excerpt") or "",
        "language": record.fields.get("language") or "",
        "json_ld": bool(record.fields.get("json_ld")),
        "opengraph": any(str(k).startswith("og_") for k in record.metadata),
    }


def main(argv: list[str]) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--smoke", action="store_true", help="first 30 dev pages only")
    args = parser.parse_args(argv)

    labels = load_labels(GT_FILE)
    ids = sorted(labels["title"])
    if args.smoke:
        ids = ids[:SMOKE_PAGES]
    for field in FIELDS:
        missing = [i for i in ids if i not in labels[field]]
        if missing:
            raise SystemExit(f"{field} labels missing for: {missing[:5]}")

    gt_dir = DEV / "ground-truth"
    html_dir = DEV / "html"
    results: dict[str, dict] = {}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for page_id in ids:
            gt = json.loads((gt_dir / f"{page_id}.json").read_text())
            results[page_id] = _extract_page(html_dir / f"{page_id}.html.gz", gt.get("url", "") or "")

    hits = {f: 0 for f in FIELDS}
    for page_id, extracted in results.items():
        for field in FIELDS:
            if _field_matches(field, labels[field][page_id], extracted[field]):
                hits[field] += 1
    n = len(ids)

    rows = []
    for field in FIELDS:
        rows.append(
            {
                "metric": "accuracy" if field in ("title", "author", "date", "description", "language") else "agreement",
                "field": field,
                "value": hits[field] / n,
                "n": n,
                "dataset": "WCXB-dev",
                "subset": "smoke-30" if args.smoke else "dev",
                "marked": "PRELIMINARY",
                "labels": "bench/comprehensive/quality_metadata-GROUND-TRUTH.md",
            }
        )
    for field in ("json_ld", "opengraph"):
        yes = sum(1 for page_id in ids if results[page_id][field])
        rows.append(
            {
                "metric": "hit_rate",
                "field": field,
                "value": yes / n,
                "n": n,
                "dataset": "WCXB-dev",
                "subset": "smoke-30" if args.smoke else "dev",
                "marked": "PRELIMINARY",
                "labels": "bench/comprehensive/quality_metadata-GROUND-TRUTH.md",
            }
        )

    harness.record(
        "quality_metadata",
        rows,
        {
            "dataset": "WCXB-dev",
            "pages": n,
            "subset": "smoke-30" if args.smoke else "dev",
            "python": sys.executable,
            "ground_truth": str(GT_FILE),
            "rules": "one table per field, labeling rules in the ground-truth header",
            "marked": "PRELIMINARY",
            "thermal": "EC-clamped i5-8350U: absolute numbers inflated ~2.4-4x; paired A/B only",
        },
    )
    print(f"quality_metadata PRELIMINARY n={n} subset={'smoke-30' if args.smoke else 'dev'}")
    for field in FIELDS:
        print(f"  {field:<12} {hits[field] / n:.4f}  (n={n})")
    print(f"  json_ld     {sum(1 for p in ids if results[p]['json_ld']) / n:.4f} hit rate")
    print(f"  opengraph   {sum(1 for p in ids if results[p]['opengraph']) / n:.4f} hit rate")


if __name__ == "__main__":
    main(sys.argv[1:])
