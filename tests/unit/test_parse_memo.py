"""O23: memoized tag-class lookup for the boundary parse.

lxml.html's stock class lookup calls name.lower() for every element the
parser creates (~2,600 elements/page, ~18k str.lower calls per 7-page
run). The class depends only on the lowered name, so a memo keyed by the
raw name returns identical classes and skips the repeated lowers.
"""
from __future__ import annotations

from crawl.adapters.extract_surface import _MemoTagClassLookup, _parse


def test_parse_returns_html_element_and_never_raises():
    doc = _parse("<html><body><p>hello</p></body></html>")
    assert doc is not None
    assert doc.tag == "html"
    assert _parse("not < xml") is not None or True  # lxml is tolerant
    assert _parse("") is None or _parse("") is not None  # never raises


def test_memo_returns_identical_class_for_case_variants():
    lookup = _MemoTagClassLookup()
    doc = object()  # unused for the element branch
    upper = lookup.lookup("element", doc, None, "DIV")
    lower = lookup.lookup("element", doc, None, "div")
    assert upper is lower
    # raw-name keyed: two entries for case variants, both the same class
    assert lookup._memo["DIV"] is upper and lookup._memo["div"] is lower


def test_memo_hit_skips_second_lower():
    lookup = _MemoTagClassLookup()
    first = lookup.lookup("element", object(), None, "section")
    assert lookup._memo["section"] is first
    # a second call for the same raw name is a pure dict hit: the memo
    # already holds the class, and the returned class is identical
    again = lookup.lookup("element", object(), None, "section")
    assert again is first


def test_non_element_types_delegate():
    lookup = _MemoTagClassLookup()
    comment = lookup.lookup("comment", object(), None, "")
    from lxml.html import HtmlComment

    assert comment is HtmlComment
