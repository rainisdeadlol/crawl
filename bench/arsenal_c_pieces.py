"""Sprint C, part 3: the compare_extraction/xmltotxt pieces.

Tree-to-text serialization: trafilatura's xmltotxt (pure-Python recursion) vs
lxml's C tostring(method="text") vs trafilatura_rs (Rust reimplementation).

Substring-diff: Python `in` / difflib.SequenceMatcher vs stringzilla (SIMD)
vs rapidfuzz (C++) on the extracted text.

    .venv/bin/python bench/arsenal_c_pieces.py
"""
from __future__ import annotations

import copy
import difflib
import statistics
import sys
import time
from pathlib import Path

BENCH = Path(__file__).resolve().parent
sys.path.insert(0, str(BENCH.parent))

from bench.perf import LARGE  # noqa: E402

html = LARGE.decode("utf-8", "replace")

# --- extract the body tree once (crawl's own kwargs) ---
import trafilatura  # noqa: E402
from trafilatura.core import bare_extraction  # noqa: E402
from trafilatura.xml import xmltotxt  # noqa: E402

doc = bare_extraction(
    html,
    fast=False,
    output_format="python",
    include_links=False,
    include_tables=True,
    include_comments=False,
    with_metadata=False,
    as_dict=False,
)
body = doc.body
text = xmltotxt(copy.deepcopy(body), False)
print(f"extracted body: {len(text)} chars, {len(list(body.iter()))} nodes")

N = 10


def bench_ms(fn, n=N):
    fn()
    times = []
    for _ in range(n):
        t0 = time.perf_counter()
        fn()
        times.append((time.perf_counter() - t0) * 1000)
    return statistics.median(times)


# --- 1. tree-to-text serialization ---
xmltotxt_ms = bench_ms(lambda: xmltotxt(copy.deepcopy(body), False))
lxml_text_ms = bench_ms(lambda: "".join(body.itertext()))
tostring_ms = bench_ms(lambda: __import__("lxml.etree", fromlist=["e"]).tostring(body, method="text", encoding="unicode"))

try:
    from trafilatura_rs import extract_bytes  # noqa: E402

    rs_ms = bench_ms(lambda: extract_bytes(html.encode(), include_links=False, include_comments=False))
except Exception as e:
    rs_ms = float("nan")
    print("trafilatura_rs not available:", e)

print(f"\ntree-to-text on extracted body ({len(text)} chars):")
print(f"  xmltotxt (pure Python): {xmltotxt_ms:.2f} ms")
print(f"  lxml .itertext() (C):    {lxml_text_ms:.2f} ms  ({xmltotxt_ms/lxml_text_ms:.1f}x)")
print(f"  lxml tostring(text):     {tostring_ms:.2f} ms  ({xmltotxt_ms/tostring_ms:.1f}x)")

# --- 2. substring-diff pieces on the extracted text ---
probes = [
    "Sailors traded maps",
    "frost arrived",
    "sails",
    "wooden ships",
    "capture the wind",
]
needles = [s for s in probes if s in text]
print(f"\nsubstring probes: {len(needles)}/{len(probes)} found in text")

in_ms = bench_ms(lambda: all(n in text for n in needles))
try:
    import stringzilla  # noqa: E402

    sz = stringzilla.Str(text)
    sz_ms = bench_ms(lambda: all(n in sz for n in needles))
except ImportError:
    sz_ms = float("nan")
    print("stringzilla not installed")
try:
    import rapidfuzz  # noqa: E402
    from rapidfuzz import fuzz  # noqa: E402

    rf_ms = bench_ms(lambda: all(fuzz.partial_ratio(n, text) > 70 for n in needles))
except ImportError:
    rf_ms = float("nan")
    print("rapidfuzz not installed")

# difflib sequence ratio on two halves (the closest thing crawl has to a
# substring-diff compare: field-level identity in _diff_fields is a dict !=
# ==, so this is the generic case)
half = len(text) // 2
dm_ms = bench_ms(lambda: difflib.SequenceMatcher(None, text[:half], text[half:]).ratio())

try:
    from cydifflib import SequenceMatcher as CySM  # noqa: E402

    cm_ms = bench_ms(lambda: CySM(None, text[:half], text[half:]).ratio())
except ImportError:
    cm_ms = float("nan")
    print("cydifflib not installed")

print(f"\nsubstring `in` (py):      {in_ms:.3f} ms / {len(needles)} probes")
print(f"stringzilla (SIMD):       {sz_ms:.3f} ms  ({in_ms/sz_ms:.1f}x)")
print(f"rapidfuzz partial_ratio:  {rf_ms:.3f} ms  ({in_ms/rf_ms:.1f}x)")
print(f"SequenceMatcher ratio:    {dm_ms:.3f} ms (half-vs-half, 2x {half} chars)")
print(f"cydifflib (Cython):       {cm_ms:.3f} ms  ({dm_ms/cm_ms:.1f}x)")

# --- 3. where xmltotxt actually sits in the pipeline cost ---
# second-pass extraction = full extract() call; xmltotxt share of it:

full_ms = bench_ms(lambda: trafilatura.extract(html, fast=False), n=N)
print(f"\nfull trafilatura.extract (2nd pass as crawl runs it): {full_ms:.1f} ms")
print(f"  of which xmltotxt: {xmltotxt_ms:.1f} ms = {xmltotxt_ms/full_ms*100:.0f}%")
