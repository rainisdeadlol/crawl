"""Sprint C, part 1d: text recovery from the MD-tree by removing refs (strip_tags semantics).

The B-tree (links=False) strips refs in prune_unwanted_sections ('after the link density
tests, which need the refs': strip_tags(tree, 'span', *(() if 'ref' in potential_tags else ('ref',)))).
If potential_tags lacks 'ref', refs are removed there, so the final body has NO refs and
txt serialization is plain. Repeating that on the C-tree (links=True) should reproduce
crawl's text exactly. Test: remove refs on a deepcopy, xmltotxt, compare.
"""
from __future__ import annotations

import gzip
import sys
from copy import deepcopy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import trafilatura

MD_KWARGS = {
    "output_format": "markdown",
    "include_links": True,
    "include_tables": True,
    "include_comments": False,
}


def remove_refs(tree):
    for ref in list(tree.iter("ref")):
        parent = ref.getparent()
        if parent is None:
            continue
        # merge full text (including children) + tail into parent at the ref's position
        idx = parent.index(ref)
        before = "".join(ref.itertext())
        after = ref.tail or ""
        if idx == 0:
            parent.text = (parent.text or "") + before + after
        else:
            prev = parent[idx - 1]
            prev.tail = (prev.tail or "") + before + after
        parent.remove(ref)


def main() -> None:
    dev = Path("~/datasets/wcxb/dev/html")
    files = sorted(dev.glob("*.html.gz"))[:24]
    from crawl.adapters.extract import _trafilatura_surface

    ok = n = 0
    for f in files:
        html = gzip.decompress(f.read_bytes()).decode("utf-8", "replace")
        rec = _trafilatura_surface(html)

        doc = trafilatura.bare_extraction(html, fast=False, as_dict=False, **MD_KWARGS)
        copy = deepcopy(doc.body)
        remove_refs(copy)
        text = trafilatura.core.xmltotxt(copy, False)

        if rec.text == text:
            ok += 1
        else:
            i = next((j for j in range(min(len(rec.text), len(text))) if rec.text[j] != text[j]), min(len(rec.text), len(text)))
            print(f"{f.stem}: DIFF at {i}: crawl={rec.text[i-50:i+60]!r} ours={text[i-50:i+60]!r}")
        n += 1
    print(f"text IDENT {ok}/{n} (refs removed, tail merged)")


if __name__ == "__main__":
    main()
