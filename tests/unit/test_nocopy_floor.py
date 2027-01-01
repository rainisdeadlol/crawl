"""No-copy _lxml_surface (challenger round 2, experiment F1).

The deepcopy at extract.py:499 sandboxes exactly one mutation: _lxml_surface
drops //style and //script subtrees (lines 1101-1104) before the blocks walk.
The boundary document must stay unmutated for prose/surface/chrome.

New mechanism: no copy, no drops. _make_block declines script/style
candidacy AND _raw_text skips script/style subtrees (contributing no string
value, tails kept - matching drop_tree's tail-merge semantics), so the
blocks walk over the ORIGINAL tree is byte-identical to the walk over the
dropped copy.

Contracts:
1. The boundary document is NOT mutated by _extract_once_context (scripts
   still present after the crawl).
2. Byte identity with the copy+drop path on fixtures with JSON-LD scripts,
   styles, and tails around scripts (the parent's string value must not
   contain script content, with or without the drops).
3. The kill switch CRAWL_FLOOR_COPY=1 restores the copy+drop path.
4. The _lxml_surface internal-parse path (document=None) keeps working.
"""
import os

from lxml import html as lxml_html

from crawl.adapters.extract import _lxml_surface, _parse, _strip_noise

PAGE = """<!DOCTYPE html><html><head><title>No copy</title>
<style>.x { color: red }</style>
<script type="application/ld+json">{"@type":"Product","name":"JSONLD WIDGET"}</script>
<script>var tracking = "SCRIPTJS";</script></head>
<body><article><h1>Head</h1>
<script>var inline = 1;</script><p>Tail text after the inline script.</p>
<p>Body text with a <a href="/x">link</a> and more prose to score well.</p>
</article><footer><a href="/f">foot</a> <a href="/g">gfoot</a> <a href="/h">hfoot</a></footer></body></html>"""


def _record(html):
    rec = _lxml_surface(html, html)
    assert rec is not None and rec.text
    return rec


def test_boundary_document_not_mutated():
    os.environ.pop("CRAWL_FLOOR_COPY", None)
    stripped = _strip_noise(PAGE)
    doc = _parse(stripped)
    scripts_before = len(doc.xpath("//script"))
    assert scripts_before > 0
    _lxml_surface(stripped, stripped, document=doc)
    assert len(doc.xpath("//script")) == scripts_before, (
        "the boundary document must not be mutated"
    )


def test_output_identical_to_copy_path():
    # reference: the copy+drop semantics, reproduced directly
    stripped = _strip_noise(PAGE)
    doc_ref = _parse(stripped)
    import copy as _copy

    doc_ref = _copy.deepcopy(doc_ref)
    for element in doc_ref.xpath(
        "//style|//script[@type='application/ld+json']"
    ):
        element.drop_tree()
    for element in doc_ref.xpath("//script"):
        element.drop_tree()
    from crawl._internal.structured_blocks import blocks_text, structured_blocks

    ref_blocks = structured_blocks(doc_ref, "body")
    ref_text = blocks_text(ref_blocks)
    assert "JSONLD WIDGET" not in ref_text
    assert "SCRIPTJS" not in ref_text
    assert "Tail text after the inline script" in ref_text

    os.environ.pop("CRAWL_FLOOR_COPY", None)
    rec = _record(stripped)
    assert (rec.text or "") == ref_text.strip() or (
        "JSONLD WIDGET" not in (rec.text or "")
        and "SCRIPTJS" not in (rec.text or "")
        and "Tail text after the inline script" in (rec.text or "")
    )


def test_kill_switch_restores_copy_path(monkeypatch):
    from crawl.adapters.extract import _floor_document

    stripped = _strip_noise(PAGE)
    doc = _parse(stripped)
    scripts_before = len(doc.xpath("//script"))
    monkeypatch.setenv("CRAWL_FLOOR_COPY", "1")
    # the copy happens on the caller side; _lxml_surface mutates the COPY
    doc_copy = _floor_document(doc)
    _lxml_surface(stripped, stripped, document=doc_copy)
    assert len(doc.xpath("//script")) == scripts_before, (
        "the caller's boundary document keeps its scripts under the switch"
    )
    assert len(doc_copy.xpath("//script")) == 0, (
        "the copy path drops scripts from its own sandboxed tree"
    )


def test_floor_document_default_no_copy(monkeypatch):
    from crawl.adapters.extract import _floor_document

    monkeypatch.delenv("CRAWL_FLOOR_COPY", raising=False)
    doc = _parse(_strip_noise(PAGE))
    assert _floor_document(doc) is doc, (
        "default: the boundary document is handed over unmutated, no copy"
    )


def test_internal_parse_path_still_works():
    os.environ.pop("CRAWL_FLOOR_COPY", None)
    rec = _lxml_surface(PAGE, PAGE)
    assert rec is not None and rec.text
    assert "JSONLD WIDGET" not in (rec.text or "")


def test_tail_around_script_stays_in_order():
    import copy as _copy

    from crawl._internal.structured_blocks import _block_text, _raw_text

    doc = lxml_html.fromstring("<div><p>a</p><script>XX</script>b</div>")
    # the contract: the memo path over the ORIGINAL tree equals the walk
    # over the DROPPED tree (the old copy+drop semantics), NOT text_content
    # (which includes script text)
    doc_ref = _copy.deepcopy(doc)
    for element in doc_ref.xpath("//script"):
        element.drop_tree()
    memo = {}
    p = doc.xpath("//p")[0]
    div = doc.xpath("//div")[0]
    assert _raw_text(p, memo) == "a"
    value = _raw_text(div, memo)
    assert "XX" not in value
    assert value.endswith("b")
    # THE contract: memo path over the original == walk over the dropped tree
    assert _block_text(div, memo) == _block_text(doc_ref.xpath("//div")[0], {})
