"""diffkit: the generic differential harness for /crawl accelerators.

Given two callables (the current implementation and the candidate), a
corpus of pages/inputs, and a rep count, this produces in one run:
  - the decision/output identity over the whole corpus (the acceptance gate),
  - the median timing of both arms (the measurement),
  - a machine-readable result dict for the ledger.

Every C port uses this instead of hand-building a new diff script; the
hand-built ones (region_diff, ldiff, deldens_diff, chal_fast) stay as
regression evidence but new ports start here.

Usage pattern:
    from bench.diffkit import differential
    result = differential(
        name="my_port",
        old=lambda html: old_path(html),
        new=lambda html: new_path(html),
        corpus=load_pages(),       # list[(name, input)]
        reps=11,
    )
    ok = result["identical"] and result["new_faster"]
"""
import hashlib
import json
import statistics
import time
from pathlib import Path

RESULTS_DIR = Path(__file__).parent / "results"


def _digest(obj):
    return hashlib.sha256(repr(obj).encode()).hexdigest()[:16]


def differential(name, old, new, corpus, reps=11, attr=None, timeout_s=600):
    """Run the identity + timing differential.

    corpus: list[(name, input)]. The inputs go to BOTH callables. When a
    callable returns an object with attributes and you only care about one
    (byte-identity on a field), pass attr.
    Returns the result dict; writes results/diffkit-<name>.json.
    """
    t0 = time.perf_counter()
    mismatches = []
    old_times, new_times = [], []
    digests = {}
    for cname, payload in corpus:
        # identity: both arms on every corpus item
        try:
            o = old(payload)
        except Exception as exc:  # noqa: BLE001 - the old arm defines truth
            o = f"RAISED:{type(exc).__name__}"
        try:
            n = new(payload)
        except Exception as exc:  # noqa: BLE001 - a raise is a mismatch
            n = f"RAISED:{type(exc).__name__}"
        if attr:
            o = getattr(o, attr, o) if not isinstance(o, str) else o
            n = getattr(n, attr, n) if not isinstance(n, str) else n
        if o != n:
            mismatches.append({"corpus": cname, "old": _digest(o), "new": _digest(n)})
        digests[cname] = _digest(n)
        # timing: interleaved reps on the LAST-shaped input (both arms warm)
        if reps:
            for _ in range(reps):
                t = time.perf_counter()
                old(payload)
                old_times.append((time.perf_counter() - t) * 1000)
                t = time.perf_counter()
                new(payload)
                new_times.append((time.perf_counter() - t) * 1000)
    result = {
        "name": name,
        "corpus_size": len(corpus),
        "identical": not mismatches,
        "mismatches": mismatches[:5],
        "old_median_ms": round(statistics.median(old_times), 3) if old_times else None,
        "new_median_ms": round(statistics.median(new_times), 3) if new_times else None,
        "speedup": round(
            statistics.median(old_times) / max(statistics.median(new_times), 1e-9), 2
        )
        if old_times
        else None,
        "digests": digests,
        "wall_s": round(time.perf_counter() - t0, 1),
    }
    RESULTS_DIR.mkdir(exist_ok=True)
    (RESULTS_DIR / f"diffkit-{name}.json").write_text(json.dumps(result, indent=1))
    tag = "IDENTICAL" if result["identical"] else "DIVERGED"
    print(
        f"### {name}: {tag} over {len(corpus)} items | "
        f"old {result['old_median_ms']} ms vs new {result['new_median_ms']} ms "
        f"({result['speedup']}x) | {result['wall_s']}s"
    )
    return result


def load_wcxb_sample(n=25, seed=3):
    """n pages from the WCXB dev split as (name, html) - the real-page corpus."""
    import gzip
    import os
    import random

    wcxb = Path(os.environ.get("CRAWL_WCXB_DIR", "~/datasets/wcxb/dev/html"))
    pages = sorted(wcxb.expanduser().glob("*.html.gz"))
    rng = random.Random(seed)
    chosen = rng.sample(pages, min(n, len(pages)))
    return [
        (p.stem, gzip.decompress(p.read_bytes()).decode("utf-8", "replace"))
        for p in chosen
    ]
