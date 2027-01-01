"""warroom: the automated optimization loop for /crawl.

Five capabilities, one CLI:

  discover   profile representative crawls, rank functions by TOTAL
             contribution to wall time (own-time share + cumulative share),
             not per-call cost. Warms up before profiling and averages
             over --reps runs so lazy imports and box noise do not lead.
  experiment run baseline vs candidate implementations over the same corpus
             with repeated measurements and variance reporting, then triage.
             Identity is checked on every rep; an unchanged result file is
             not rewritten.
  track      run the standard benchmark subset and append it to the
             history (bench/results/history.jsonl) with regression deltas.
             Every run is recorded (same_sha marks an unchanged commit),
             with --reps samples per page for the per-page median.
  updates    check every direct dependency (runtime + optional extras) for a
             newer PyPI release and report only the ones that matter.
  lock       every benchmarking subcommand holds bench/.bench.lock (flock) so
             two jobs can never contaminate each other's measurements; a
             second job refuses instead of running.

Triage classes (experiment):
  faster-and-identical   outputs byte-identical AND clearly faster
  faster-but-different   faster but outputs differ (fidelity review needed)
  slower                 identical but not faster
  inconclusive           the variance bands overlap; rerun quieter or with
                         more reps

All results land in bench/results/ as JSON. Every number is measured this
run; nothing is estimated.
"""
from __future__ import annotations

import argparse
import cProfile
import dataclasses
import fcntl
import hashlib
import json
import os
import pstats
import statistics
import subprocess
import sys
import time
import tomllib
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from importlib import metadata as importlib_metadata
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
RESULTS = Path(os.environ.get("CRAWL_WARROOM_RESULTS") or REPO / "bench" / "results")
# The per-run discovery snapshots are generated hourly by the war-room
# cron: they live outside the repo so the tree stays publish-clean
# (a blind review flagged the untracked artifacts bypassing the hygiene gate).
PROFILES = Path(os.environ.get("CRAWL_WARROOM_PROFILES") or Path.home() / ".cache" / "crawl-warroom")
LOCKFILE = REPO / "bench" / ".bench.lock"
HISTORY = Path(os.environ.get("CRAWL_WARROOM_HISTORY") or RESULTS / "history.jsonl")


def _log_session(path: Path, data: dict) -> None:
    """Append the session to the one-file history (sessions-all.jsonl).

    SESSIONS resolves from PROFILES at call time: tests monkeypatch PROFILES
    to a tmp dir, and a module-level binding would keep writing to the import
    machine's cache (CI: FileNotFoundError on a fresh runner).
    """
    sessions = PROFILES / "sessions-all.jsonl"
    sessions.parent.mkdir(parents=True, exist_ok=True)
    with sessions.open("a") as f:
        f.write(json.dumps({"file": path.name, "data": data}) + "\n")


class BenchBusy(RuntimeError):
    pass


class BenchLock:
    """ flock on bench/.bench.lock; held for the whole benchmark. """

    def __init__(self) -> None:
        self._fd = None

    def __enter__(self):
        self._fd = open(LOCKFILE, "w")
        try:
            fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self._fd.close()
            raise BenchBusy(
                "another benchmark job holds bench/.bench.lock; refusing to "
                "run (parallel measurements contaminate each other)"
            ) from None
        return self

    def __exit__(self, *exc):
        try:
            fcntl.flock(self._fd, fcntl.LOCK_UN)
        finally:
            self._fd.close()
        return False


def git_sha() -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True, timeout=10
        )
        return out.stdout.strip()[:12] if out.returncode == 0 else "unknown"
    except Exception:  # noqa: BLE001
        return "unknown"


def _load_corpus(n):
    from bench.diffkit import load_wcxb_sample

    return load_wcxb_sample(n)


def _corpus_url(name: str) -> str:
    """The WCXB page's source URL, or '' when the dataset is not staged."""
    root = Path(
        os.environ.get("CRAWL_WCXB_DIR", "~/datasets/wcxb/dev/html")
    ).expanduser()
    try:
        data = json.loads((root.parent / "ground-truth" / f"{name}.json").read_text())
    except (OSError, ValueError):
        return ""
    return str(data.get("url") or "")


def _profile_extract(html: str, url: str = ""):
    """The product extraction path: the full ExtractPort, not one inner surface."""
    from crawl.adapters.extract import TrafilaturaExtractPort

    return TrafilaturaExtractPort().extract(
        html.encode("utf-8", "ignore"), url or "https://example.com/page"
    )


def _owner(file: str) -> str:
    """Where a profiled function lives: crawl, its package, builtin or other."""
    if "/site-packages/" in file:
        return file.split("/site-packages/", 1)[1].split("/", 1)[0]
    if "/crawl/" in file:
        return "crawl"
    if not file or file.startswith("<") or file == "~":
        return "builtin"
    return "other"


def cmd_discover(args) -> int:
    """Profile representative crawls; rank by total wall-time contribution."""
    pages = [
        (name, html, _corpus_url(name)) for name, html in _load_corpus(args.pages)
    ]
    reps = max(1, getattr(args, "reps", 1))
    # cProfile only sees the calling thread; keep the Rust passes sequential
    # and on the main thread while profiling so the attribution is complete.
    saved_parallel = os.environ.get("CRAWL_PARALLEL_PASSES")
    saved_overlap = os.environ.get("CRAWL_OVERLAP_DOM")
    os.environ["CRAWL_PARALLEL_PASSES"] = "0"
    os.environ["CRAWL_OVERLAP_DOM"] = "0"
    try:
        return _discover_profile(pages, reps, args)
    finally:
        if saved_parallel is None:
            os.environ.pop("CRAWL_PARALLEL_PASSES", None)
        else:
            os.environ["CRAWL_PARALLEL_PASSES"] = saved_parallel
        if saved_overlap is None:
            os.environ.pop("CRAWL_OVERLAP_DOM", None)
        else:
            os.environ["CRAWL_OVERLAP_DOM"] = saved_overlap


def _discover_profile(pages, reps: int, args) -> int:
    # Warm up first: lazy imports and one-time constants otherwise land at the
    # top of the ranking (BufferedReader.read, _imp.create_dynamic, marshal).
    if pages:
        try:
            _profile_extract(pages[0][1], pages[0][2])
        except Exception as exc:  # noqa: BLE001 - a bad page is data, not a crash
            print(f"  warmup page raised {type(exc).__name__}: ignored")
    pr = cProfile.Profile()
    pr.enable()
    for _ in range(reps):
        for _name, html, url in pages:
            try:
                _profile_extract(html, url)
            except Exception as exc:  # noqa: BLE001 - a bad page is data, not a crash
                print(f"  page raised {type(exc).__name__}: skipped")
    pr.disable()
    stream = open("/dev/null", "w")
    stats = pstats.Stats(pr, stream=stream)
    total = stats.total_tt
    rows = []
    for func, (cc, nc, tt, ct, callers) in stats.stats.items():
        if tt / reps < 0.0005:  # sub-0.5ms own-time per rep: ranking noise
            continue
        file, line, name = func
        calls = nc / reps
        rows.append(
            {
                "own_ms": round(tt / reps * 1000, 2),
                "own_share_pct": round(tt / total * 100, 2) if total else 0,
                "cum_ms": round(ct / reps * 1000, 2),
                "cum_share_pct": round(ct / total * 100, 2) if total else 0,
                "calls": int(calls) if calls.is_integer() else round(calls, 2),
                "total_calls": nc,
                "per_call_us": round(ct / max(nc, 1) * 1e6, 1),
                "owner": _owner(file),
                "func": f"{file.split('/')[-1]}:{line}:{name}",
            }
        )
    rows.sort(key=lambda r: -float(r["own_ms"]))
    by_cum = sorted(rows, key=lambda r: -float(r["cum_ms"]))
    hot_calls = sorted(rows, key=lambda r: -float(r["calls"]))
    result = {
        "kind": "discover",
        "sha": git_sha(),
        "pages": len(pages),
        "reps": reps,
        "total_ms": round(total / reps * 1000, 1),
        "calls_note": "calls are per rep",
        "ranked_by_total_contribution": rows[: args.top],
        "ranked_by_cumulative": by_cum[: args.top],
        "hot_calls": hot_calls[: args.top],
    }
    RESULTS.mkdir(exist_ok=True)
    PROFILES.mkdir(parents=True, exist_ok=True)
    out = PROFILES / f"profile-{args.label}.json"
    out.write_text(json.dumps(result, indent=1))
    _log_session(out, result)
    print(
        f"profiled {len(pages)} pages x {reps} reps (warm), "
        f"total {result['total_ms']} ms/rep -> {out}"
    )
    print(f"{'own_ms':>8} {'own%':>6} {'cum%':>6} {'calls':>9} {'owner':>12}  function")
    for r in rows[: args.top]:
        print(
            f"{r['own_ms']:>8} {r['own_share_pct']:>6} {r['cum_share_pct']:>6} "
            f"{r['calls']:>9} {r['owner']:>12}  {r['func']}"
        )
    print(f"--- hot calls (calls per rep, top {min(args.top, 10)})")
    print(f"{'calls':>9} {'own_ms':>8} {'own%':>6} {'us/call':>8} {'owner':>12}  function")
    for r in hot_calls[: min(args.top, 10)]:
        print(
            f"{r['calls']:>9} {r['own_ms']:>8} {r['own_share_pct']:>6} "
            f"{r['per_call_us']:>8} {r['owner']:>12}  {r['func']}"
        )
    return 0


def _triage(idle, old_m, new_m, old_iqr, new_iqr) -> str:
    if not idle:
        return "faster-but-different" if new_m < old_m else "different"
    # clear win: >=3% faster with disjoint IQR bands, or a blowout (<0.90)
    ratio = new_m / old_m if old_m else 1.0
    disjoint = new_iqr[1] < old_iqr[0] or old_iqr[1] < new_iqr[0]
    if ratio < 0.97 and (disjoint or ratio < 0.90):
        return "faster-and-identical"
    if ratio > 1.03 and (disjoint or ratio > 1.10):
        return "slower"
    return "inconclusive"


def _iqr(times):
    xs = sorted(times)
    if len(xs) < 4:
        return (xs[0], xs[-1]) if xs else (0, 0)
    q1 = xs[len(xs) // 4]
    q3 = xs[(3 * len(xs)) // 4]
    return (q1, q3)


def cmd_experiment(args) -> int:
    """Baseline vs candidate over the same corpus, repeated, triaged."""
    import importlib


    mod_old, fn_old = args.old.split(":")
    mod_new, fn_new = args.new.split(":")
    old = getattr(importlib.import_module(mod_old), fn_old)
    new = getattr(importlib.import_module(mod_new), fn_new)

    pages = _load_corpus(args.pages)
    corpus = [(n, h.encode("utf-8", "ignore")) for n, h in pages]
    old_t, new_t = [], []
    mismatches = 0
    for i in range(args.reps):
        for name, payload in corpus:
            t = time.perf_counter()
            o = old(payload)
            old_t.append((time.perf_counter() - t) * 1000)
            t = time.perf_counter()
            n = new(payload)
            new_t.append((time.perf_counter() - t) * 1000)
            if o != n:
                mismatches += 1
    idle = mismatches == 0
    old_m, new_m = statistics.median(old_t), statistics.median(new_t)
    result = {
        "kind": "experiment",
        "name": args.name,
        "sha": git_sha(),
        "corpus": len(corpus),
        "reps": args.reps,
        "outputs_identical": idle,
        "mismatches": mismatches,
        "old": {
            "median_ms": round(old_m, 3),
            "stdev_ms": round(statistics.stdev(old_t), 3) if len(old_t) > 1 else 0,
            "iqr_ms": [round(x, 3) for x in _iqr(old_t)],
            "min_ms": round(min(old_t), 3),
            "max_ms": round(max(old_t), 3),
        },
        "new": {
            "median_ms": round(new_m, 3),
            "stdev_ms": round(statistics.stdev(new_t), 3) if len(new_t) > 1 else 0,
            "iqr_ms": [round(x, 3) for x in _iqr(new_t)],
            "min_ms": round(min(new_t), 3),
            "max_ms": round(max(new_t), 3),
        },
        "verdict": _triage(
            idle, old_m, new_m, _iqr(old_t), _iqr(new_t)
        ),
    }
    RESULTS.mkdir(exist_ok=True)
    out = RESULTS / f"experiment-{args.name}.json"
    payload = json.dumps(result, indent=1)
    if not out.exists() or out.read_text() != payload:
        out.write_text(payload)
    print(
        f"{args.name}: {result['verdict']} | old {old_m:.2f} ms vs new {new_m:.2f} ms "
        f"({new_m / old_m:.2f}x) | identical={idle} | reps {args.reps} x {len(corpus)}"
    )
    return 0


def cmd_track(args) -> int:
    """Run the standard subset, append to the history, report the deltas."""

    from crawl.adapters.extract import _trafilatura_surface

    pages = _load_corpus(args.pages)
    reps = max(1, getattr(args, "reps", 1))
    warm = []
    digests = {}
    record_digests = {}
    extract_module = ""
    for name, html in pages:
        r = _trafilatura_surface(html)
        if not extract_module:
            try:
                import trafilatura

                extract_module = trafilatura.extract.__module__
            except Exception:  # noqa: BLE001 - a broken probe is reported, not fatal
                extract_module = "unknown"
        digests[name] = hashlib.sha256(
            json.dumps([r.title, r.text, r.markdown, r.tables], default=str).encode()
        ).hexdigest()[:16]
        record_digests[name] = hashlib.sha256(
            json.dumps(dataclasses.asdict(r), sort_keys=True, default=str).encode()
        ).hexdigest()[:16]
        samples = []
        for _ in range(reps):
            t = time.perf_counter()
            _trafilatura_surface(html)
            samples.append((time.perf_counter() - t) * 1000)
        warm.append(statistics.median(samples))
    entry = {
        "sha": git_sha(),
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "pages": len(pages),
        "reps": reps,
        "warm_median_ms": round(statistics.median(warm), 2),
        "warm_stdev_ms": round(statistics.stdev(warm), 2) if len(warm) > 1 else 0,
        "extract_module": extract_module,
        "rs_active": extract_module.startswith("trafilatura_rs"),
        "trafilatura_rs_version": _installed_version("trafilatura-rs"),
        "digests": digests,
        "record_digests": record_digests,
    }
    prev = None
    if HISTORY.exists():
        lines = HISTORY.read_text().strip().splitlines()
        if lines:
            prev = json.loads(lines[-1])
    if prev:
        same_sha = prev.get("sha") == entry["sha"]
        entry["same_sha"] = same_sha
        d = entry["warm_median_ms"] - prev["warm_median_ms"]
        pct = d / prev["warm_median_ms"] * 100 if prev["warm_median_ms"] else 0
        if "record_digests" in prev:
            drift = sum(
                1
                for k, v in record_digests.items()
                if prev["record_digests"].get(k) not in (None, v)
            )
        else:
            drift = sum(
                1 for k, v in digests.items() if prev.get("digests", {}).get(k) not in (None, v)
            )
        entry["delta_ms"] = round(d, 2)
        entry["delta_pct"] = round(pct, 2)
        entry["digest_drift_pages"] = drift
        print(
            f"vs {prev['sha']}{' (same sha)' if same_sha else ''}: warm "
            f"{prev['warm_median_ms']} -> {entry['warm_median_ms']} ms "
            f"({pct:+.1f}%), digest drift {drift}/{len(digests)}"
        )
    HISTORY.parent.mkdir(exist_ok=True)
    with HISTORY.open("a") as f:
        f.write(json.dumps(entry) + "\n")
    print(
        f"tracked {entry['sha']}: warm median {entry['warm_median_ms']} ms "
        f"over {len(pages)} pages x {reps} reps"
    )
    return 0


def _requirement_name(spec: str) -> str:
    """Distribution name from a PEP 508 requirement string."""
    name = spec.split(";", 1)[0].strip()
    for sep in ("==", ">=", "<=", "!=", "~=", ">", "<", "["):
        name = name.split(sep, 1)[0]
    return name.strip()


def _dependency_names() -> list[str]:
    """Direct runtime + optional dependency names, plus the accelerators."""
    data = tomllib.loads((REPO / "pyproject.toml").read_text())
    names: list[str] = []
    specs = list(data.get("project", {}).get("dependencies", []))
    for group in data.get("project", {}).get("optional-dependencies", {}).values():
        specs.extend(group)
    for spec in specs:
        name = _requirement_name(spec)
        if name and name not in names:
            names.append(name)
    return sorted(names)


def _installed_version(name: str) -> str | None:
    try:
        return importlib_metadata.version(name)
    except importlib_metadata.PackageNotFoundError:
        return None


def _pypi_latest(name: str) -> dict:
    """Latest PyPI release for one project: version + upload date."""
    request = urllib.request.Request(
        f"https://pypi.org/pypi/{name}/json",
        headers={"User-Agent": "crawl-warroom/1.0 (+https://github.com/rainisdeadlol/crawl)"},
    )
    last_exc: Exception | None = None
    for attempt in range(2):
        try:
            with urllib.request.urlopen(request, timeout=8) as response:
                data = json.load(response)
            latest = str(data["info"]["version"])
            files = data.get("releases", {}).get(latest) or []
            released = str(files[0].get("upload_time") or "")[:10] if files else ""
            return {"latest": latest, "released": released}
        except Exception as exc:  # noqa: BLE001 - network error is data, not a crash
            last_exc = exc
            if attempt == 0:
                time.sleep(1)
    raise last_exc


def _accelerator_note() -> str:
    """The trafilatura-rs accelerator status: missing, inert, or active."""
    rs_version = _installed_version("trafilatura-rs")
    tf_version = _installed_version("trafilatura") or "?"
    if not rs_version:
        return (
            f"trafilatura-rs: not installed (optional accelerate extra); "
            f"/crawl uses trafilatura {tf_version}"
        )
    try:
        import trafilatura_rs

        reproduces = sorted(
            {str(pair[0]) for pair in getattr(trafilatura_rs, "REPRODUCES", ())}
        )
        if reproduces and tf_version not in reproduces:
            return (
                f"trafilatura-rs {rs_version}: reproduces trafilatura "
                f"{'/'.join(reproduces)} only; /crawl uses {tf_version}, accelerator inert"
            )
    except Exception:  # noqa: BLE001 - missing import is not a loop failure
        return ""
    return ""


def cmd_updates(args) -> int:
    """Report newer PyPI releases for every dependency /crawl actually uses."""
    if os.environ.get("CRAWL_WARROOM_UPDATES") == "0":
        print("UPDATES : skipped (CRAWL_WARROOM_UPDATES=0)")
        return 0
    names = _dependency_names()

    def check(name: str) -> dict:
        installed = _installed_version(name)
        try:
            info = _pypi_latest(name)
            return {
                "name": name,
                "installed": installed,
                "latest": info["latest"],
                "released": info["released"],
                "update": bool(installed and installed != info["latest"]),
            }
        except Exception as exc:  # noqa: BLE001 - one failed check must not stop the rest
            return {
                "name": name,
                "installed": installed,
                "latest": None,
                "released": "",
                "update": False,
                "error": f"{name}: {type(exc).__name__}: {exc}",
            }

    # Four workers matches the crawl's concurrency cap; PyPI is a small JSON GET.
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows: list[dict] = list(pool.map(check, names))
    updates = [row for row in rows if row["update"]]
    errors = [row["error"] for row in rows if row.get("error")]
    accelerator = _accelerator_note()
    label = getattr(args, "label", None) or time.strftime("%Y%m%d-%H%M%S")
    result = {
        "kind": "updates",
        "sha": git_sha(),
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "checked": len(rows),
        "updates": updates,
        "errors": errors,
        "accelerator_note": accelerator,
        "rows": rows,
    }
    PROFILES.mkdir(parents=True, exist_ok=True)
    (PROFILES / f"updates-{label}.json").write_text(json.dumps(result, indent=1))
    _log_session(PROFILES / f"updates-{label}.json", result)
    print("UPDATES :")
    if updates:
        for row in updates:
            print(
                f"  - {row['name']}: {row['installed']} -> {row['latest']} "
                f"(released {row['released'] or '?'})"
            )
    else:
        print("  none")
    if accelerator:
        print(f"  - {accelerator}")
    for error in errors:
        print(f"  - check failed: {error}")
    return 0


def cmd_loop(args) -> int:
    """The full cycle: discover -> registered experiments -> track -> updates.

    The registered experiments live in bench/experiments.json:
    [{"name": ..., "old": "module:func", "new": "module:func"}]. Each is
    the baseline-vs-candidate pair the loop re-measures every cycle; new
    candidates get registered once and measured forever after.
    """
    total_rc = 0
    print(f"=== warroom loop, {git_sha()} ===")
    rc = cmd_discover(args)
    total_rc |= max(rc, 0)
    exp_file = REPO / "bench" / "experiments.json"
    if getattr(args, "skip_experiments", False):
        print("experiments skipped (--skip-experiments)")
    elif exp_file.exists():
        experiments = json.loads(exp_file.read_text())
        if not experiments:
            print("no registered experiments")
        for exp in experiments:
            print(f"--- experiment: {exp['name']}")
            exp_args = argparse.Namespace(**vars(args))
            exp_args.name = exp["name"]
            exp_args.old = exp["old"]
            exp_args.new = exp["new"]
            exp_args.reps = exp.get("reps", 3)
            try:
                rc = cmd_experiment(exp_args)
            except Exception as exc:  # noqa: BLE001 - one bad pair must not kill the loop
                print(f"  experiment {exp['name']} failed: {type(exc).__name__}: {exc}")
                rc = 0
            total_rc |= max(rc, 0)
    else:
        print("no bench/experiments.json: no registered experiments")
    rc = cmd_track(args)
    total_rc |= max(rc, 0)
    rc = cmd_updates(args)
    total_rc |= max(rc, 0)
    return total_rc


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("discover")
    sub.add_parser("experiment")
    sub.add_parser("track")
    sub.add_parser("updates")
    loop_p = sub.add_parser("loop")
    loop_p.add_argument("--skip-experiments", action="store_true")
    for name in ("discover", "loop"):
        p = sub.choices[name]
        p.add_argument("--pages", type=int, default=8 if name == "loop" else 6)
        p.add_argument("--reps", type=int, default=3)
    for name in ("experiment", "track"):
        p = sub.choices[name]
        p.add_argument("--pages", type=int, default=8)
    sub.choices["discover"].add_argument("--top", type=int, default=20)
    sub.choices["discover"].add_argument("--label", default=time.strftime("%Y%m%d-%H%M%S"))
    sub.choices["experiment"].add_argument("--name", required=True)
    sub.choices["experiment"].add_argument("--old", required=True, help="module:function (baseline)")
    sub.choices["experiment"].add_argument("--new", required=True, help="module:function (candidate)")
    sub.choices["experiment"].add_argument("--reps", type=int, default=3)
    sub.choices["track"].add_argument("--reps", type=int, default=3)
    sub.choices["updates"].add_argument("--label", default=time.strftime("%Y%m%d-%H%M%S"))
    args = parser.parse_args(argv)
    if args.cmd == "loop":
        args.top = 20
        args.label = time.strftime("%Y%m%d-%H%M%S")
    if args.cmd == "experiment" and not args.reps:
        parser.error("--reps must be >= 1")
    try:
        with BenchLock():
            return {"discover": cmd_discover, "experiment": cmd_experiment,
                    "track": cmd_track, "updates": cmd_updates,
                    "loop": cmd_loop}[args.cmd](args)
    except BenchBusy as exc:
        print(f"warroom: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
