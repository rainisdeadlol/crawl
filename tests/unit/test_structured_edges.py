"""Edge branches of crawl._internal.structured: malformed blocks, caps, nesting."""

from crawl._internal.structured import jsonld, summary
from crawl._internal.structured_blocks import _block_text

_OPEN = '<script type="application/ld+json">'
_CLOSE = "</script>"


def _block(body: str) -> str:
    return f"{_OPEN}{body}{_CLOSE}"


def test_block_text_leaf_fast_path_and_container_fallback():
    class Leaf:
        text = "  alpha   beta  "
        def __len__(self):
            return 0
        def text_content(self):
            raise AssertionError("a leaf must not call text_content")

    class Container:
        text = "alpha "
        def __len__(self):
            return 1
        def __iter__(self):
            return iter(())
        def text_content(self):
            return "alpha beta"

    assert _block_text(Leaf()) == "alpha beta"
    assert _block_text(Container()) == "alpha beta"


def test_empty_html_returns_no_nodes():
    assert jsonld("") == []
    assert jsonld("<!-- no structured data -->") == []


def test_unclosed_script_block_is_skipped_without_scan():
    # No closing tag inside the window: cursor jumps past the block.
    assert jsonld(_OPEN + '{"name":"orphan"}') == []


def test_empty_block_is_skipped():
    assert jsonld(_OPEN + _CLOSE) == []


def test_non_list_parsed_payload_is_skipped():
    assert jsonld(_block('"just a string"')) == []
    assert jsonld(_block("42")) == []


def test_items_without_identity_keys_are_skipped():
    html = _block('{"@graph":[{"foo":1},{"headline":"Real"}]}')
    nodes = jsonld(html)
    assert nodes == [{"headline": "Real"}]


def test_graph_unwrap_keeps_context_and_filters_internal_keys():
    html = _block(
        '{"@context":"https://schema.org","@graph":'
        '[{"@type":"Product","name":"Widget","$$meta":1,"@context":"ignored"}]}'
    )
    nodes = jsonld(html)
    assert nodes == [
        {"@context": "https://schema.org", "@type": "Product", "name": "Widget"}
    ]


def test_single_object_block_is_wrapped():
    assert jsonld(_block('{"@type":"Thing","name":"Solo"}')) == [
        {"@type": "Thing", "name": "Solo"}
    ]


def test_limit_caps_nodes_across_blocks():
    html = _block('{"@type":"Thing","name":"a"}') + _block('{"@type":"Thing","name":"b"}')
    assert len(jsonld(html, limit=1)) == 1
    assert jsonld(html, limit=1)[0]["name"] == "a"


def test_repair_returns_empty_when_every_candidate_is_empty_or_invalid():
    # Empty CDATA content produces empty repair candidates and no nodes.
    assert jsonld(_block("<![CDATA[]]>")) == []


def test_repair_handles_cdata_and_trailing_comma():
    cdata = "<![CDATA[{\"@type\":\"Thing\",\"name\":\"FromCdata\"}]]>"
    assert jsonld(_block(cdata))[0]["name"] == "FromCdata"
    trailing = '{"@type":"Thing","name":"Trimmed",}'
    assert jsonld(_block(trailing))[0]["name"] == "Trimmed"


def test_repair_unescapes_entities_when_json_only_parses_after_unescape():
    # Trailing comma rejects the raw form; the unescaped form is valid JSON.
    body = '{"@type":"Thing","name":"Fish & Chips",}'
    assert jsonld(_block(body))[0]["name"] == "Fish & Chips"


def test_summary_empty_and_long_text_short_circuit():
    node = {"name": "X"}
    assert summary([], "short") == ""
    assert summary([node], "x" * 600) == ""


def test_summary_reads_dict_values_and_nested_offers():
    nodes = [
        {"author": {"name": "Ada"}, "price": {"value": "9.99"}},
        {"offers": {"price": "12.50", "priceCurrency": "EUR"}},
    ]
    lines = summary(nodes, "thin").splitlines()
    assert "author: Ada" in lines
    assert "price: 9.99" in lines
    assert "price: 12.50" in lines
    assert "priceCurrency: EUR" in lines


def test_summary_reads_nested_aggregate_rating_and_keeps_duplicate_names():
    nodes = [
        {"name": "Same", "aggregateRating": {"ratingValue": "4.5", "reviewCount": "120"}},
        {"name": "Same"},
    ]
    lines = summary(nodes, "thin").splitlines()
    # Duplicate raw values are not suppressed: lines are stored pre-formatted.
    assert lines == [
        "name: Same",
        "ratingValue: 4.5",
        "reviewCount: 120",
        "name: Same",
    ]


def test_summary_truncates_values_and_limits_nodes_to_five():
    long_name = "n" * 200
    nodes = [{"name": long_name}] + [{"name": f"item-{i}"} for i in range(6)]
    lines = summary(nodes, "thin").splitlines()
    assert lines[0] == "name: " + "n" * 160
    assert len(lines) == 5
    assert [line for line in lines if line.startswith("name: item")] == [
        "name: item-0",
        "name: item-1",
        "name: item-2",
        "name: item-3",
    ]
