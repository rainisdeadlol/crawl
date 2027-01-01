from __future__ import annotations

import argparse
import atexit
import json
import sys
import tomllib

from crawl import __version__, appconfig, config
from crawl.api import crawl, crawl_frontier, crawl_many, run_with_diagnostics
from crawl.digest import render
from crawl.schema import CrawlRequest


def _record_line(payload: dict) -> str:
    """One compact JSON line per record. Byte-identical to the orjson output
    this replaced (orjson dropped 2027-01-01: PYSEC-2026-4403/4404/4405/4406,
    no upstream fix; the 31x serialization edge is irrelevant at CLI scale)."""
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

# O13 daemon-held browser (opt-in CRAWL_BROWSER_DAEMON=1): one launcher per
# process, reused across requests. In `crawl serve` this lives for the
# daemon's lifetime, so JS-shell crawls skip the ~1.1 s browser launch after
# the first. None-initialized global, fresh-assigned inside the getter (the
# no-module-state gate's accepted shape); atexit owns the teardown.
_SHARED_BROWSER_HOLDER = None


def _shared_browser_holder():
    global _SHARED_BROWSER_HOLDER
    if not appconfig.env_flag("CRAWL_BROWSER_DAEMON"):
        return None
    if _SHARED_BROWSER_HOLDER is None:
        from crawl.adapters.browser import BrowserHolder

        holder = BrowserHolder()
        atexit.register(holder.close)
        _SHARED_BROWSER_HOLDER = holder
    return _SHARED_BROWSER_HOLDER


def _filter_fields(fields: dict, mode: str) -> dict:
    """Output modes for AI consumers: smallest useful representation.

    ``full`` is the raw shape. The other modes drop surfaces an agent did not
    ask for so tokens are not spent re-reading boilerplate they will ignore.
    The url/status/errors envelope is kept by the caller.
    """
    if mode == "changes":
        # Empty on first sight: there is no previous row to diff against.
        return dict(fields.get("changes") or {})
    if mode == "full":
        # The diff is a derived surface, not part of the raw field shape;
        # it ships only in changes mode.
        return {key: value for key, value in fields.items() if key != "changes"}
    keep = {
        "content": ("title", "text", "metadata", "structured_summary"),
        "structured": (
            "tables", "structured_data", "metadata", "links", "links_meta",
            "images_meta",
        ),
        "metadata": ("title", "metadata", "links", "page_type", "http_status"),
    }.get(mode, ())
    return {k: fields[k] for k in keep if k in fields}


def _argv_flag_value(argv: list[str] | None, flag: str, conv):
    """The value of `--flag value` / `--flag=value` in argv, or None.

    The LAST occurrence wins, matching argparse. None also covers a value the
    conversion rejects; argparse rejects those on a real run, so the config
    file's value is the honest thing to show.
    """
    argv = argv or []
    found = None
    for i, a in enumerate(argv):
        if a == flag and i + 1 < len(argv):
            try:
                found = conv(argv[i + 1])
            except ValueError:
                found = None
        elif a.startswith(flag + "="):
            try:
                found = conv(a[len(flag) + 1:])
            except ValueError:
                found = None
    return found


def main(argv: list[str] | None = None) -> int:
    # Config verbs run before URL parsing: they need no URL. --config selects
    # the file they inspect and validate; crawls take their settings from
    # environment variables today.
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--print-config" in argv or "--check-config" in argv:
        config_path = _argv_flag_value(argv, "--config", str)
        if config_path is None or config_path == "":
            if "--config" in argv or any(a.startswith("--config=") for a in argv):
                # --config given with no value (dangling or --config=): a
                # usage error, never a silent fall back to the default
                # discovery path (challenger r3-03: --config= validated the
                # default config and said ok)
                print("crawl: --config requires a path", file=sys.stderr)
                return 2
        try:
            merged = appconfig.load(config_path)
        except (ValueError, OSError, tomllib.TOMLDecodeError) as exc:
            print(f"crawl: invalid configuration: {exc}", file=sys.stderr)
            return 1
        # CLI flags beat the file in the printed view too, so --print-config
        # shows the values a run with the same argv would use (challenger r1 F1).
        for key, flag, conv in (("crawl.workers", "--workers", int),
                                ("crawl.deadline_s", "--deadline", float),
                                ("crawl.worker_mode", "--worker-mode", str)):
            value = _argv_flag_value(argv, flag, conv)
            if value is None:
                continue  # flag absent, or argparse rejects the value on a run
            if key == "crawl.worker_mode" and value not in ("fresh", "persistent"):
                continue
            merged[key] = (value, "flag")
        # A run clamps workers and the deadline before crawling; the printed
        # view shows the same clamps, not the raw request (challenger r2 F5,
        # and r3-05 for the floor: a sub-floor deadline silently becomes 0.1).
        if "crawl.workers" in merged:
            _w, _src = merged["crawl.workers"]
            merged["crawl.workers"] = (max(1, min(int(_w), config.MAX_WORKERS)), _src)
        if "crawl.deadline_s" in merged:
            _d, _src = merged["crawl.deadline_s"]
            merged["crawl.deadline_s"] = (
                max(0.1, min(float(_d), config.DEADLINE_S)), _src)
        errors, warnings = appconfig.validate(merged)
        for w in warnings:
            print(f"crawl: warning: {w}", file=sys.stderr)
        if "--print-config" in argv:
            print(appconfig.print_config(merged))
        if errors:
            for e in errors:
                print(f"crawl: config error: {e}", file=sys.stderr)
            return 1
        if "--check-config" in argv:
            print("configuration ok")
        return 0

    parser = argparse.ArgumentParser(prog="crawl", description="Fetch a URL, get clean structured content.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--config", default=None, help="path to a crawl.toml configuration file")
    parser.add_argument("--print-config", action="store_true",
                        help="print the effective configuration and exit")
    parser.add_argument("--check-config", action="store_true",
                        help="validate the configuration and exit")
    parser.add_argument("urls", nargs="+", help="one or more http(s) URLs")
    parser.add_argument("--workers", type=int, default=config.MAX_WORKERS,
                        help="max concurrent worker processes for batch crawls")
    parser.add_argument("--worker-mode", choices=["fresh", "persistent"], default="persistent",
                        help="fresh retires a worker per URL; persistent reuses it")
    parser.add_argument("--cache-mode", choices=["bypass", "read_write", "hit_only", "miss_only"],
                        default="read_write", help="how the disk cache is used")
    parser.add_argument("--deadline", type=float, default=config.DEADLINE_S,
                        help="per-URL budget in seconds")
    parser.add_argument("--allow-local-fixture", action="store_true",
                        help="permit loopback/private addresses (for local fixtures)")
    parser.add_argument("--no-retry", action="store_true",
                        help="disable the automatic second attempt for unusable rows")
    parser.add_argument("--mode",
                        choices=["full", "content", "structured", "metadata", "changes", "digest"],
                        default="full",
                        help="output fields: full shape, the smallest useful "
                             "representation for the task, or only the "
                             "field-level diff against the previously stored "
                             "version (empty on first sight); digest reads the "
                             "cache and reports changed urls without crawling")
    parser.add_argument("--frontier", type=int, default=0, metavar="N",
                        help="treat the single URL as a seed, discover and crawl up to N URLs")
    parser.add_argument("--depth", type=int, default=0, metavar="N",
                        help="with --frontier: follow links found in crawled pages for N more rounds")
    parser.add_argument("--enhanced", action="store_true",
                        help="authorize third-party enrichment lanes (each sends the target URL "
                             "to its service); a lane can still be switched off by its own "
                             "CRAWL_* variable")
    args = parser.parse_args(argv)
    if args.config == "":
        # --config= names no file: a usage error, never the discovered default
        parser.error("--config requires a path")
    # A negative or zero cap is a usage error, never a silent empty run
    # (--frontier -1 exited 0 with no output: the red-team finding).
    if args.frontier < 0:
        parser.error('--frontier must be >= 0')
    if args.depth < 0:
        parser.error('--depth must be >= 0')
    if args.workers < 1:
        parser.error('--workers must be >= 1')
    # The config file is a real input of a run, and an explicitly named file
    # that is missing or malformed is a loud error, never a silent fallback
    # (the red-team finding: --config /nonexistent.toml exited 0).
    from crawl import appconfig as _appconfig

    try:
        _merged_cfg = _appconfig.load(config_path=args.config or None)
    except ValueError as _exc:
        parser.error(str(_exc))
    # the CLI default for workers comes from the merged config when the user
    # did not name it (the file values were previously read by nothing)
    _cfg_workers = _merged_cfg.get("crawl.workers", (None, ""))[0]
    if _cfg_workers is not None and _argv_flag_value(argv, "--workers", str) is None:
        args.workers = int(_cfg_workers)
    _cfg_worker_mode = _merged_cfg.get("crawl.worker_mode", (None, ""))[0]
    if (_cfg_worker_mode is not None
            and _argv_flag_value(argv, "--worker-mode", str) is None):
        args.worker_mode = str(_cfg_worker_mode)
    _cfg_deadline = _merged_cfg.get("crawl.deadline_s", (None, ""))[0]
    if _cfg_deadline is not None and _argv_flag_value(argv, "--deadline", str) is None:
        args.deadline = float(_cfg_deadline)
    # The same gate --check-config applies, on the run path too: a file that
    # fails validation is a loud error, never silently clamped values
    # (challenger r2 F2: workers=0 crawled happily with 1 worker).
    _cfg_errors, _cfg_warnings = _appconfig.validate(_merged_cfg)
    for _w in _cfg_warnings:
        print(f"crawl: warning: {_w}", file=sys.stderr)
    if _cfg_errors:
        for _e in _cfg_errors:
            print(f"crawl: config error: {_e}", file=sys.stderr)
        return 1
    if args.mode == "digest":
        # A cache report, not a crawl: no requests, no validation, no network.
        print(render(list(args.urls)), end="")
        return 0

    workers = max(1, min(args.workers, config.MAX_WORKERS))
    deadline = max(0.1, min(args.deadline, config.DEADLINE_S))
    if deadline < args.deadline:
        # Name the source: a file-supplied value must not be reported as a
        # flag the user never passed (challenger r2 F6).
        _cap_src = ("--deadline" if _argv_flag_value(argv, "--deadline", str) is not None
                    else "crawl.toml deadline_s")
        print(
            f"crawl: warning: {_cap_src} {args.deadline} exceeds the "
            f"{config.DEADLINE_S}s budget; using {deadline}s",
            file=sys.stderr,
        )
    rejected: list[tuple[str, str]] = []
    results: list = []
    try:
        if args.frontier:
            if len(args.urls) != 1:
                parser.error("--frontier takes exactly one seed URL")
            results = run_with_diagnostics(
                crawl_frontier(
                    args.urls[0],
                    max_urls=args.frontier,
                    depth=args.depth,
                    consent="enhanced" if args.enhanced else "standard",
                    worker_mode=args.worker_mode,
                    max_workers=workers,
                    deadline_s=deadline,
                    cache_mode=args.cache_mode,
                    allow_local_fixture=args.allow_local_fixture,
                    retry_on_error=not args.no_retry,
                )
            )
        else:
            requests: list[CrawlRequest] = []
            for i, url in enumerate(args.urls):
                try:
                    requests.append(
                        CrawlRequest(
                            schema_version=1,
                            url=url,
                            request_id=f"cli-{i}",
                            deadline_s=deadline,
                            cache_mode=args.cache_mode,
                            allow_local_fixture=args.allow_local_fixture,
                            retry_on_error=not args.no_retry,
                            consent="enhanced" if args.enhanced else "standard",
                        )
                    )
                except ValueError as exc:
                    rejected.append((url, str(exc)))
            if rejected and not requests:
                # Nothing crawlable: a usage error, not a partial result.
                hint = ""
                if str(args.urls[0]).startswith("file:"):
                    hint = (". For a local file, serve it over HTTP on localhost"
                            " and retry with --allow-local-fixture.")
                print(f"crawl: {rejected[0][1]}{hint}", file=sys.stderr)
                return 2
            if len(requests) == 1:
                holder = _shared_browser_holder()
                if holder is not None:
                    # The holder owns the loop its launcher is pinned to, so
                    # the crawl runs on it (api._crawl_one's pattern), not on
                    # a fresh asyncio.run loop.
                    results = [holder.run(crawl(requests[0], browser_holder=holder))]
                else:
                    results = [run_with_diagnostics(crawl(requests[0]))]
            elif requests:
                results = run_with_diagnostics(
                    crawl_many(requests, worker_mode=args.worker_mode, max_workers=workers)
                )
            for url, reason in rejected:
                # One invalid URL must not sink the rest of the batch.
                print(
                    json.dumps(
                        {"url": url, "status": "error", "fields": {},
                         "errors": [f"invalid URL: {reason}"]},
                        ensure_ascii=False,
                    )
                )
    except ValueError as exc:
        # Frontier seed validation happens at the request boundary; a bad
        # scheme is a usage error, not a traceback.
        hint = ""
        if str(args.urls[0]).startswith("file:"):
            hint = (". For a local file, serve it over HTTP on localhost"
                    " and retry with --allow-local-fixture.")
        print(f"crawl: {exc}{hint}", file=sys.stderr)
        return 2
    for result in results:
        payload = {
            "url": result.url,
            "status": result.status,
            "fields": _filter_fields(result.fields, args.mode),
            "errors": result.errors,
        }
        print(_record_line(payload))
    return 0 if (not rejected and all(r.status == "ok" for r in results)) else 1


if __name__ == "__main__":
    # Module-run guard, not observable from an imported module.
    sys.exit(main())  # pragma: no cover