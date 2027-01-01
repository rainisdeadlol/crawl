"""Sprint C, part 1c: the one-pass design check.

Design: ONE bare_extraction with the MD option set (links=True, comments=False).
  - markdown = determine_returnstring(doc, md_opts)  -> proven byte-identical (24/24)
  - text     = xmltotxt(copy-with-refs-unwrapped, False)  -> does this reproduce
               crawl's text contract exactly?
Also: how many pages carry comments in crawl's text field at all?
"""
from __future__ import annotations

import gzip
import sys
from copy import deepcopy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import trafilatura
from trafilatura.settings import Extractor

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


def unwrap_refs(tree):
    """Ref-without-target renders as [text] brackets; txt contract needs text only."""
    for ref in tree.iter("ref"):
        ref.tag = "span"
    return tree


def main() -> None:
    dev = Path("~/datasets/wcxb/dev/html")
    files = sorted(dev.glob("*.html.gz"))[:24]
    from crawl.adapters.extract import _trafilatura_surface

    ok_t = ok_md = n = comments_pages = 0
    for f in files:
        html = gzip.decompress(f.read_bytes()).decode("utf-8", "replace")
        rec = _trafilatura_surface(html)  # the champion contract

        doc = trafilatura.bare_extraction(html, fast=False, as_dict=False, **MD_KWARGS)
        md = trafilatura.core.determine_returnstring(
            doc, Extractor(output_format="markdown", fast=False, comments=False, links=True, tables=True, with_metadata=False)
        )

        copy = deepcopy(doc.body)
        unwrap_refs(copy)
        text = trafilatura.core.xmltotxt(copy, False)

        if rec.text == text:
            ok_t += 1
        else:
            i = next((j for j in range(min(len(rec.text), len(text))) if rec.text[j] != text[j]), min(len(rec.text), len(text)))
            print(f"{f.stem}: text DIFF at {i}: crawl={rec.text[i-50:i+60]!r} ours={text[i-50:i+60]!r}")
        if rec.markdown == md:
            ok_md += 1
        comments_pages += bool(getattr(doc, "commentsbody", None) is not None and trafilatura.core.xmltotxt(doc.commentsbody, False))
        n += 1
    print(f"text  IDENT {ok_t}/{n}  (refs unwrapped on MD tree)")
    print(f"md    IDENT {ok_md}/{n}  (determine_returnstring on MD tree)")
    print(f"pages where crawl text includes comments: {comments_pages}/{n}")


if __name__ == "__main__":
    main()
