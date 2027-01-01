"""JSON-LD repair chain: malformed blocks the naive parse skips.

Cases ported from extruct's test_jsonld.py (BSD-3) so the chain is proven
against the same malformations that motivated it upstream."""

import json

from crawl._internal.structured import jsonld


def _page(block):
    return f"<html><head><script type=\"application/ld+json\">{block}</script></head><body></body></html>"


def test_valid_block_unchanged():
    block = json.dumps({"@type": "Article", "headline": "Hi"})
    assert jsonld(_page(block)) == [{"@type": "Article", "headline": "Hi"}]


def test_cdata_wrapped_block():
    block = "<![CDATA[" + json.dumps({"@type": "Article", "headline": "Hi"}) + "]]>"
    assert jsonld(_page(block)) == [{"@type": "Article", "headline": "Hi"}]


def test_js_comment_framing_lines():
    inner = json.dumps({"@type": "Article", "headline": "Hi"})
    block = f"// preload\n{inner}\n// end"
    assert jsonld(_page(block)) == [{"@type": "Article", "headline": "Hi"}]


def test_js_single_quote_escape_in_value():
    block = "{\"@type\": \"Article\", \"headline\": \"It\\'s fine\"}"
    assert jsonld(_page(block)) == [{"@type": "Article", "headline": "It's fine"}]


def test_js_hex_escape_in_value():
    block = "{\"@type\": \"Article\", \"headline\": \"caf\\x27 note\"}"
    assert jsonld(_page(block)) == [{"@type": "Article", "headline": "caf\x27 note"}]


def test_unescaped_quote_inside_value():
    block = '{"@type": "Article", "headline": "the "best" page"}'
    assert jsonld(_page(block)) == [{"@type": "Article", "headline": "the \"best\" page"}]


def test_trailing_junk_after_value():
    block = json.dumps({"@type": "Article", "headline": "Hi"}) + "};"
    assert jsonld(_page(block)) == [{"@type": "Article", "headline": "Hi"}]


def test_concatenated_values():
    first = json.dumps({"@type": "Article", "headline": "One"})
    second = json.dumps({"@type": "Article", "headline": "Two"})
    got = jsonld(_page(first + second))
    assert [node["headline"] for node in got] == ["One", "Two"]


def test_url_inside_value_survives_comment_strip():
    block = '{"@type": "Article", "headline": "Hi", "url": "https://example.test/a"}'
    assert jsonld(_page(block)) == [
        {"@type": "Article", "headline": "Hi", "url": "https://example.test/a"}
    ]


def test_trailing_comma_still_repaired():
    block = '{"@type": "Article", "headline": "Hi",}'
    assert jsonld(_page(block)) == [{"@type": "Article", "headline": "Hi"}]
