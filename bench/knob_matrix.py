"""The fidelity-vs-speed frontier: trafilatura's speed knobs vs the WCXB dev sample.

Fires AFTER the looting lanes finish (the measurement-discipline rule: no
concurrent timing runs). Each knob combo reports the time and the output
delta vs the current shipped configuration on the same pages.

Usage: ./.venv/bin/python bench/knob_matrix.py [N_PAGES]
"""
import gzip
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from crawl._internal import trafilatura_patches  # noqa: E402

DEV = Path("~/datasets/wcxb/dev/html").expanduser()


def load_pages(n):
    from crawl.adapters.extract import _extraction_html

    pages = sorted(DEV.glob("*.html.gz"))
    pages = pages[:: max(1, len(pages) // n)][:n]
    out = []
    for p in pages:
        html = gzip.decompress(p.read_bytes()).decode("utf-8", "replace")
        out.append((p.name, _extraction_html(html)))
    return out


def run_combo(pages, label, **over):
    """One knob combo over all pages: wall time + per-page text hash."""
    import trafilatura

    trafilatura_patches.apply()
    kwargs = {
        "include_links": False,
        "include_tables": True,
        "include_comments": True,
        "with_metadata": True,
    }
    kwargs.update(over)
    times = []
    hashes = {}
    for name, html in pages:
        t0 = time.perf_counter()
        doc = trafilatura.bare_extraction(html, as_dict=False, **kwargs)
        times.append((time.perf_counter() - t0) * 1000)
        hashes[name] = hash(doc.text if doc else "")
    med = statistics.median(times)
    print(f"{label:34s} median {med:7.1f} ms/page")
    return med, hashes


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 40
    trafilatura_patches.revert()
    pages = load_pages(n)
    print(f"{len(pages)} dev pages\n")

    combos = [
        ("baseline (fast=False)", {}),
        ("fast=True", {"fast": True}),
        ("fast=True + no-tables", {"fast": True, "include_tables": False}),
        ("no-tables", {"include_tables": False}),
        ("no-comments", {"include_comments": False}),
    ]
    base_h = None
    for label, over in combos:
        med, h = run_combo(pages, label, **over)
        if base_h is None:
            base_h = h
            same = "baseline"
        else:
            diff = sum(1 for k in h if h[k] != base_h[k])
            same = f"{diff}/{len(h)} pages differ"
        print(f"{'':34s} -> {same}\n")


if __name__ == "__main__":
    main()
