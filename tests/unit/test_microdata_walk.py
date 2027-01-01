"""In-tree microdata walk: itemscope pages the JSON-LD path misses."""
from pathlib import Path

from lxml import html as lxml_html

from crawl._internal.structured import jsonld, microdata, summary
from crawl.adapters.extract import TrafilaturaExtractPort

FIXTURE = Path(__file__).resolve().parents[2] / "crawl" / "fixtures" / "microdata-only.html"
URL = "https://example.test/oak-chair"

PRODUCT = {
    "@type": "https://schema.org/Product",
    "name": "Oak Reading Chair",
    "sku": "OAK-114",
    "description": "Solid oak frame with a woven seat.",
    "offers": {
        "@type": "https://schema.org/Offer",
        "availability": "https://schema.org/InStock",
        "priceCurrency": "USD",
        "price": "129.00",
    },
}


def _html() -> str:
    return FIXTURE.read_text(encoding="utf-8")


def test_jsonld_lane_misses_the_fixture():
    assert jsonld(_html()) == []


def test_microdata_shapes_a_product_like_jsonld():
    doc = lxml_html.fromstring(_html())
    assert microdata(doc) == [PRODUCT]


def test_microdata_summary_carries_nested_offer_fields():
    lines = summary([PRODUCT], "thin").splitlines()
    assert "name: Oak Reading Chair" in lines
    assert "description: Solid oak frame with a woven seat." in lines
    assert "price: 129.00" in lines
    assert "priceCurrency: USD" in lines
    assert "availability: https://schema.org/InStock" in lines
    assert "sku: OAK-114" in lines


def test_microdata_itemref_and_repeated_properties():
    doc = lxml_html.fromstring(
        """
        <div id="extra"><span itemprop="author">Ada</span></div>
        <div itemscope itemtype="https://schema.org/Book" itemref="extra">
          <meta itemprop="name" content="Field Notes">
          <span itemprop="author">Grace</span>
        </div>
        """
    )
    # Descendant properties ship before itemref properties, as in extruct.
    assert microdata(doc) == [
        {
            "@type": "https://schema.org/Book",
            "name": "Field Notes",
            "author": ["Grace", "Ada"],
        }
    ]


def test_microdata_empty_root_and_property_less_items():
    assert microdata(None) == []
    assert microdata(lxml_html.fromstring("<html><body><p>plain</p></body></html>")) == []
    # An item with a type but no properties keeps its own text.
    doc = lxml_html.fromstring(
        '<li itemscope itemtype="https://schema.org/SiteNavigationElement">About</li>'
    )
    assert microdata(doc) == [
        {"@type": "https://schema.org/SiteNavigationElement", "value": "About"}
    ]


def test_port_fills_structured_data_and_summary_from_microdata():
    record = TrafilaturaExtractPort().extract(_html().encode(), URL)
    assert record.fields["structured_data"] == [PRODUCT]
    assert "name: Oak Reading Chair" in record.fields["structured_summary"]
    assert "price: 129.00" in record.fields["structured_summary"]


def test_jsonld_wins_when_both_syntaxes_are_present():
    body = (
        b'<html><body>'
        b'<script type="application/ld+json">'
        b'{"@type":"Article","headline":"JSON-LD headline"}'
        b"</script>"
        b'<ol itemscope itemtype="https://schema.org/BreadcrumbList">'
        b'<li itemprop="name">Home</li></ol>'
        b"</body></html>"
    )
    record = TrafilaturaExtractPort().extract(body, URL)
    data = record.fields["structured_data"]
    assert [node.get("headline") for node in data] == ["JSON-LD headline"]
    assert all("@type" not in node or node["@type"] == "Article" for node in data)
