"""Full-port /crawl extraction benchmark on the WCXB dev sample.

Every row runs TrafilaturaExtractPort.extract on a real page, times it, and
hashes the full record (dataclasses.asdict). Use --abba to compare
CRAWL_OVERLAP_DOM=0 against 1 on the same pages in alternating rounds.

    .venv/bin/python bench/op_fullport.py --pages 25 --reps 5 --out bench/results/op-wcxb-25.json
    .venv/bin/python bench/op_fullport.py --pages 25 --abba 4
"""
from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import os
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bench.diffkit import load_wcxb_sample  # noqa: E402
from crawl.adapters.extract import TrafilaturaExtractPort  # noqa: E402

URL = "https://example.com/page"


def _digest(record) -> str:
    payload = dataclasses.asdict(record)
    # fields.filedate is trafilatura's max_date default (= today,
    # metadata.py:657): it rolls with the calendar day, so hashing it made
    # every cross-day digest comparison falsely red (25/25 on 2026-12-26
    # against the 12-24 artifacts; the wave gates were all same-day and
    # never saw it). Normalize it out; compare content only.
    fields = dict(payload.get("fields") or {})
    fields.pop("filedate", None)
    payload["fields"] = fields
    serialized = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(serialized.encode()).hexdigest()[:16]


def _run_pages(pages, port, reps: int):
    per_page: dict[str, float] = {}
    digests: dict[str, str] = {}
    samples: list[float] = []
    for name, html in pages:
        body = html.encode("utf-8", "ignore")
        row = []
        record = None
        for _ in range(reps):
            start = time.perf_counter()
            record = port.extract(body, URL)
            row.append((time.perf_counter() - start) * 1000)
        per_page[name] = round(statistics.median(row), 2)
        samples.extend(row)
        digests[name] = _digest(record)
    return {
        "pages": len(pages),
        "reps": reps,
        "median_ms": round(statistics.median(samples), 2),
        "mean_ms": round(statistics.mean(samples), 2),
        "sum_medians_ms": round(sum(per_page.values()), 2),
        "per_page": per_page,
        "digests": digests,
    }


def _abba(pages, rounds: int) -> int:
    port = TrafilaturaExtractPort()
    for arm in ("0", "1"):
        os.environ["CRAWL_OVERLAP_DOM"] = arm
        port.extract(pages[0][1].encode("utf-8", "ignore"), URL)
    samples = {"0": {}, "1": {}}
    digests = {"0": {}, "1": {}}
    for rnd in range(rounds):
        order = ("0", "1") if rnd % 2 == 0 else ("1", "0")
        for arm in order:
            os.environ["CRAWL_OVERLAP_DOM"] = arm
            for name, html in pages:
                start = time.perf_counter()
                record = port.extract(html.encode("utf-8", "ignore"), URL)
                samples[arm].setdefault(name, []).append(
                    (time.perf_counter() - start) * 1000
                )
                if rnd == 0:
                    digests[arm][name] = _digest(record)
    med = {
        arm: {name: statistics.median(row) for name, row in samples[arm].items()}
        for arm in samples
    }
    diffs = sum(1 for name in med["0"] if digests["0"][name] != digests["1"][name])
    before = sum(med["0"].values())
    after = sum(med["1"].values())
    print(f"ABBA rounds={rounds} pages={len(pages)} digest_diffs={diffs}")
    for arm in ("0", "1"):
        sums = [
            sum(samples[arm][name][i] for name in samples[arm])
            for i in range(rounds)
        ]
        print(f"  arm CRAWL_OVERLAP_DOM={arm}: per-round sums {[round(x, 1) for x in sums]}")
    print(
        f"  sum_medians {before:.2f} -> {after:.2f} ms "
        f"({(after / before - 1) * 100:+.2f}%)"
    )
    print(f"  median_of_page_medians {statistics.median(med['0'].values()):.2f} -> "
          f"{statistics.median(med['1'].values()):.2f} ms")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pages", type=int, default=25)
    parser.add_argument("--reps", type=int, default=5)
    parser.add_argument("--abba", type=int, default=0)
    parser.add_argument("--out", default="")
    args = parser.parse_args(argv)
    pages = load_wcxb_sample(args.pages)
    if args.abba:
        return _abba(pages, args.abba)
    port = TrafilaturaExtractPort()
    port.extract(pages[0][1].encode("utf-8", "ignore"), URL)  # warm-up
    result = _run_pages(pages, port, args.reps)
    summary = {k: v for k, v in result.items() if k not in ("per_page", "digests")}
    print(json.dumps(summary))
    print(
        "slowest:",
        sorted(result["per_page"].items(), key=lambda kv: -kv[1])[:8],
    )
    if args.out:
        Path(args.out).write_text(json.dumps(result, indent=1))
        print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
