"""Sprint C, part 1b: characterize the text divergence of variant C (links=True tree).

Runs crawl's ACTUAL extraction surface on one WCXB dev page, then compares:
  - crawl text (baseline, links=False tree)
  - variant C text (links=True tree)
  and shows the exact first diffs. Read-only: no crawl/ modifications.
"""
from __future__ import annotations

import gzip
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import trafilatura
from trafilatura.settings import Extractor

BARE_KWARGS = {
    "output_format": "python",
    "include_links": False,
    "include_tables": True,
    "include_comments": True,
    "with_metadata": True,
    "date_extraction_params": {"extensive_search": False, "original_date": True},
}
MD_KWARGS = {
    "output_format": "markdown",
    "include_links": True,
    "include_tables": True,
    "include_comments": False,
}


def bare_text(doc) -> str:
    body = trafilatura.core.xmltotxt(doc.body, False) if doc else ""
    comments = trafilatura.core.xmltotxt(doc.commentsbody, False) if doc else ""
    return body + ("\n" + comments if comments else "")


def md_serialize(doc) -> str:
    opts = Extractor(
        output_format="markdown", fast=False, comments=False, links=True, tables=True, with_metadata=False
    )
    return trafilatura.core.determine_returnstring(doc, opts)


def crawl_current_text(html: str) -> str:
    """The real crawl path: trafilatura_surface_body in crawl/adapters/extract.py."""
    from crawl.adapters.extract import _trafilatura_surface

    rec = _trafilatura_surface(html)
    return rec.text


def main() -> None:
    dev = Path("~/datasets/wcxb/dev/html")
    files = sorted(dev.glob("*.html.gz"))
    for f in files[:3]:
        html = gzip.decompress(f.read_bytes()).decode("utf-8", "replace")
        ct = crawl_current_text(html)

        doc_b = trafilatura.bare_extraction(html, fast=False, as_dict=False, **BARE_KWARGS)
        t_b = bare_text(doc_b)

        doc_c = trafilatura.bare_extraction(html, fast=False, as_dict=False, **MD_KWARGS)
        t_c = bare_text(doc_c)

        print(f"=== {f.stem}: crawl text {len(ct)} chars, B-tree {len(t_b)}, C-tree {len(t_c)}")
        print(f"  crawl vs B-tree: {'IDENT' if ct == t_b else 'DIFF'}")
        print(f"  crawl vs C-tree: {'IDENT' if ct == t_c else 'DIFF'}")
        if ct != t_c:
            # locate first divergence
            i = next((j for j in range(min(len(ct), len(t_c))) if ct[j] != t_c[j]), min(len(ct), len(t_c)))
            print("  first diff at", i)
            print("    crawl:", repr(ct[max(0, i - 60):i + 90]))
            print("    C    :", repr(t_c[max(0, i - 60):i + 90]))
            # counts of bracket markers
            print(f"    '[' count crawl={ct.count('[')} C={t_c.count('[')}")
        md_c = md_serialize(doc_c)
        md_serialize(doc_b)
        print(f"  md from C-tree: {'IDENT to baseline md' if md_c == trafilatura.extract(html, fast=False, **MD_KWARGS) else 'DIFF'}")
        print()


if __name__ == "__main__":
    main()
