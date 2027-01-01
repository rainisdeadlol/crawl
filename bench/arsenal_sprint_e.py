"""Sprint E instrumentation: four spies over the WCXB dev corpus.

Warroom discover ranked the top non-core items; this script names the
call sites behind each one:

  re       which call sites pass string patterns through re._compile,
           and which of those actually recompile at runtime (cache miss)
  copy     copy.copy / copy.deepcopy source: site, object type, cost
  catstags extract_catstags split: regex-search time vs xpath+block_text
  parse    every document_fromstring site with cost and caller chain

Run from /crawl:

  .venv/bin/python bench/arsenal_sprint_e.py re
  .venv/bin/python bench/arsenal_sprint_e.py copy
  .venv/bin/python bench/arsenal_sprint_e.py catstags
  .venv/bin/python bench/arsenal_sprint_e.py parse
  .venv/bin/python bench/arsenal_sprint_e.py all

Read-only: monkeypatches at runtime only, no crawl/ source touched.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
RESULTS = REPO / "bench" / "results"
RE_PKG = str(Path(re.__file__).parent)
SCRIPT = str(Path(__file__).resolve())


def _walk(skip: int, prefixes: tuple[str, ...] = ()) -> str:
    """First frame outside this script and the given skip prefixes."""
    frame = sys._getframe(skip)
    while frame is not None:
        fname = frame.f_code.co_filename
        if (
            fname == SCRIPT
            or fname.startswith(RE_PKG)
            or any(fname.startswith(p) for p in prefixes)
            or fname.startswith("<")
        ):
            frame = frame.f_back
            continue
        return f"{Path(fname).name}:{frame.f_lineno}:{frame.f_code.co_name}"
    return "<unknown>"


def load_pages(n: int = 8):
    from bench.diffkit import load_wcxb_sample

    return load_wcxb_sample(n)


def run_corpus(kind: str, spy) -> None:
    from crawl.adapters.extract import _trafilatura_surface

    pages = load_pages()
    spy.install()
    spy.begin()
    for name, html in pages:
        spy.page = name
        try:
            _trafilatura_surface(html)
        except Exception as exc:  # noqa: BLE001 - a bad page is data, not a crash
            print(f"  page raised {type(exc).__name__}: skipped")
    spy.end()
    spy.report()


class ReSpy:
    """Track str-pattern passes through re._compile and actual compiles.

    Every string-pattern re.search/re.match/re.split/... funnels into
    re._compile; on a cache miss it calls re._compiler.compile, which is
    the only place the interpreter actually pays for a pattern. Both are
    wrapped: the _compile wrapper sees every str pass (hit or miss), the
    compiler wrapper sees only misses and times them.
    """

    def __init__(self):
        self.page = "?"
        self.calls = Counter()      # (site, pattern) -> str passes
        self.misses = Counter()      # (site, pattern) -> cache misses (compiles)
        self.miss_ms = Counter()    # (site, pattern) -> ms spent compiling
        self._orig_compile = re._compiler.compile
        self._orig_re_compile = re._compile

    def install(self):
        spy = self

        def compiler_compile(p, flags=0):
            t0 = time.perf_counter()
            r = spy._orig_compile(p, flags)
            dt = (time.perf_counter() - t0) * 1000
            pat = p if isinstance(p, str) else getattr(p, "pattern", repr(p))
            key = (_walk(1), pat[:64])
            spy.misses[key] += 1
            spy.miss_ms[key] += dt
            return r

        def re_compile(pattern, flags=0):
            if isinstance(pattern, str):
                if isinstance(flags, re.RegexFlag):
                    flags = flags.value
                spy.calls[(_walk(2), pattern[:64])] += 1
            return spy._orig_re_compile(pattern, flags)

        re._compiler.compile = compiler_compile
        re._compile = re_compile

    def begin(self):
        pass

    def end(self):
        pass

    def report(self):
        out = {
            "kind": "re",
            "pages": spy_pages,
            "str_passes": sum(self.calls.values()),
            "compiles": sum(self.misses.values()),
            "compile_ms": round(sum(self.miss_ms.values()), 1),
            "sites": [],
        }
        for (site, pat), n in self.calls.most_common():
            m = self.miss_ms.get((site, pat), 0.0)
            out["sites"].append(
                {
                    "site": site,
                    "pattern": pat,
                    "str_calls": n,
                    "compiles": self.misses.get((site, pat), 0),
                    "compile_ms": round(m, 2),
                }
            )
        RESULTS.mkdir(exist_ok=True)
        (RESULTS / "sprint-e-re.json").write_text(json.dumps(out, indent=1))
        print(f"str-pattern _compile passes: {out['str_passes']}")
        print(f"actual compiles (cache misses): {out['compiles']} "
              f"in {out['compile_ms']} ms")
        print(f"{'calls':>7} {'miss':>6} {'ms':>8}  site:pattern")
        for row in out["sites"][:25]:
            print(f"{row['str_calls']:>7} {row['compiles']:>6} "
                  f"{row['compile_ms']:>8.2f}  {row['site']}  {row['pattern']}")


class CopySpy:
    """copy.copy / copy.deepcopy source attribution.

    trafilatura does `from copy import copy`, so the module binding is
    patched directly (patching copy.copy alone would miss those calls).
    """

    TARGETS = [
        ("copy", "copy", "copy.copy"),
        ("copy", "deepcopy", "copy.deepcopy"),
        ("trafilatura.utils", "copy", "trafilatura.utils.copy"),
        ("trafilatura.htmlprocessing", "deepcopy", "trafilatura.htmlprocessing.deepcopy"),
        ("trafilatura.xml", "deepcopy", "trafilatura.xml.deepcopy"),
    ]

    def __init__(self):
        self.page = "?"
        self.rows = Counter()   # (site, kind, type) -> count
        self.ms = Counter()      # (site, kind, type) -> ms
        self._origs = {}

    def install(self):
        import copy as _copy_mod
        import importlib

        spy = self

        def make_spy(fn, kind):
            def wrapped(x, *a, **k):
                t0 = time.perf_counter()
                try:
                    return fn(x, *a, **k)
                finally:
                    dt = (time.perf_counter() - t0) * 1000
                    key = (_walk(1), kind, type(x).__name__)
                    spy.rows[key] += 1
                    spy.ms[key] += dt

            return wrapped

        self._origs[("copy", "copy")] = _copy_mod.copy
        self._origs[("copy", "deepcopy")] = _copy_mod.deepcopy
        _copy_mod.copy = make_spy(_copy_mod.copy, "copy")
        _copy_mod.deepcopy = make_spy(_copy_mod.deepcopy, "deepcopy")
        for modname, attr, label in self.TARGETS:
            if modname in ("copy",):
                continue
            mod = importlib.import_module(modname)
            orig = getattr(mod, attr)
            self._origs[(modname, attr)] = orig
            setattr(mod, attr, make_spy(orig, "deepcopy" if attr == "deepcopy" else "copy"))

    def begin(self):
        pass

    def end(self):
        pass

    def report(self):
        out = {
            "kind": "copy",
            "pages": spy_pages,
            "total_calls": sum(self.rows.values()),
            "total_ms": round(sum(self.ms.values()), 1),
            "sites": [],
        }
        for key, n in self.rows.most_common():
            site, kind, tname = key
            out["sites"].append(
                {
                    "site": site,
                    "kind": kind,
                    "type": tname,
                    "calls": n,
                    "total_ms": round(self.ms[key], 2),
                    "mean_us": round(self.ms[key] / n * 1000, 1),
                }
            )
        RESULTS.mkdir(exist_ok=True)
        (RESULTS / "sprint-e-copy.json").write_text(json.dumps(out, indent=1))
        print(f"copy calls: {out['total_calls']} in {out['total_ms']} ms")
        print(f"{'calls':>7} {'ms':>8} {'mean_us':>8}  site:kind:type")
        for row in out["sites"][:25]:
            print(f"{row['calls']:>7} {row['total_ms']:>8.2f} "
                  f"{row['mean_us']:>8.1f}  {row['site']}:{row['kind']}:{row['type']}")


class CatstagsSpy:
    """extract_catstags: total vs the regex-search slice."""

    def __init__(self):
        self.page = "?"
        self.total_ms = 0.0
        self.total_calls = 0
        self.re_ms = 0.0
        self.re_calls = 0
        self._orig_search = re.search

    def install(self):
        import importlib

        spy = self
        meta = importlib.import_module("trafilatura.metadata")
        self._orig_fn = meta.extract_catstags

        def timed_catstags(metatype, tree):
            t0 = time.perf_counter()
            try:
                return spy._orig_fn(metatype, tree)
            finally:
                spy.total_ms += (time.perf_counter() - t0) * 1000
                spy.total_calls += 1

        meta.extract_catstags = timed_catstags

        def timed_search(pattern, string, *a, **k):
            caller = sys._getframe(1).f_code.co_filename
            if isinstance(pattern, str) and caller.endswith("trafilatura/metadata.py"):
                t0 = time.perf_counter()
                try:
                    return spy._orig_search(pattern, string, *a, **k)
                finally:
                    spy.re_ms += (time.perf_counter() - t0) * 1000
                    spy.re_calls += 1
            return spy._orig_search(pattern, string, *a, **k)

        re.search = timed_search

    def begin(self):
        pass

    def end(self):
        pass

    def report(self):
        out = {
            "kind": "catstags",
            "pages": spy_pages,
            "calls": self.total_calls,
            "total_ms": round(self.total_ms, 2),
            "regex_search_ms": round(self.re_ms, 2),
            "regex_search_calls": self.re_calls,
            "xpath_plus_blocktext_ms": round(self.total_ms - self.re_ms, 2),
        }
        RESULTS.mkdir(exist_ok=True)
        (RESULTS / "sprint-e-catstags.json").write_text(json.dumps(out, indent=1))
        print(json.dumps(out, indent=1))


class ParseSpy:
    """Every document_fromstring site, its cost, and its caller chain."""

    def __init__(self):
        self.page = "?"
        self.records = []  # (site, caller2, nbytes, ms)
        self._orig = None

    def install(self):
        import lxml.html as _lh

        spy = self
        spy._orig = _lh.document_fromstring

        def timed_dfs(html, *a, **k):
            t0 = time.perf_counter()
            try:
                return spy._orig(html, *a, **k)
            finally:
                dt = (time.perf_counter() - t0) * 1000
                nbytes = len(html) if isinstance(html, (str, bytes)) else -1
                site = _walk(1, prefixes=(_LXML_HTML_DIR,))
                caller2 = _walk(2, prefixes=(_LXML_HTML_DIR,))
                spy.records.append((site, caller2, nbytes, dt, spy.page))

        _lh.document_fromstring = timed_dfs

    def begin(self):
        pass

    def end(self):
        pass

    def report(self):
        agg = Counter()
        ms = Counter()
        for site, caller2, nbytes, dt, page in self.records:
            key = (site, caller2)
            agg[key] += 1
            ms[key] += dt
        out = {
            "kind": "parse",
            "pages": spy_pages,
            "total_calls": len(self.records),
            "total_ms": round(sum(r[3] for r in self.records), 2),
            "sites": [],
        }
        for (site, caller2), n in agg.most_common():
            out["sites"].append(
                {
                    "site": site,
                    "caller": caller2,
                    "calls": n,
                    "total_ms": round(ms[(site, caller2)], 2),
                    "mean_ms": round(ms[(site, caller2)] / n, 3),
                }
            )
        RESULTS.mkdir(exist_ok=True)
        (RESULTS / "sprint-e-parse.json").write_text(json.dumps(out, indent=1))
        print(f"document_fromstring calls: {out['total_calls']} "
              f"in {out['total_ms']} ms")
        print(f"{'calls':>7} {'ms':>9} {'mean_ms':>8}  site <- caller")
        for row in out["sites"]:
            print(f"{row['calls']:>7} {row['total_ms']:>9.2f} "
                  f"{row['mean_ms']:>8.3f}  {row['site']} <- {row['caller']}")


import lxml.html as _lxml_html

_LXML_HTML_DIR = str(Path(_lxml_html.__file__).parent) + "/"


def main(argv=None) -> int:
    global spy_pages
    ap = argparse.ArgumentParser()
    ap.add_argument("kind", choices=["re", "copy", "catstags", "parse", "all"])
    ap.add_argument("--pages", type=int, default=8)
    args = ap.parse_args(argv)
    spy_pages = args.pages

    kinds = ["re", "copy", "catstags", "parse"] if args.kind == "all" else [args.kind]
    for kind in kinds:
        spy = {
            "re": ReSpy,
            "copy": CopySpy,
            "catstags": CatstagsSpy,
            "parse": ParseSpy,
        }[kind]()
        print(f"=== {kind} ===")
        run_corpus(kind, spy)
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
