"""Structured data survives extraction and fills thin pages."""
import json

from crawl.adapters.extract import TrafilaturaExtractPort

URL = "https://example.test/product"
PORT = TrafilaturaExtractPort()


def test_jsonld_product_surface_and_summary():
    payload = {
        "@context": "https://schema.org",
        "@type": "Product",
        "name": "Titan Widget",
        "offers": {"price": "49.99", "priceCurrency": "USD", "availability": "InStock"},
    }
    body = (
        '<html><head><title>Titan Widget</title>'
        f'<script type="application/ld+json">{json.dumps(payload)}</script>'
        '</head><body><h1>Widget</h1></body></html>'
    ).encode()
    record = PORT.extract(body, URL)
    data = record.fields["structured_data"]
    assert data[0]["name"] == "Titan Widget"
    assert data[0]["offers"]["price"] == "49.99"
    summary = record.fields["structured_summary"]
    assert "name: Titan Widget" in summary
    assert "price: 49.99" in summary
    assert "availability: InStock" in summary


def test_jsonld_graph_and_malformed_blocks():
    graph = {"@context": "https://schema.org", "@graph": [
        {"@type": "Article", "headline": "A headline", "description": "A description."},
        {"@type": "Person", "name": "Ada"},
    ]}
    body = (
        '<html><body>'
        f'<script type="application/ld+json">{json.dumps(graph)}</script>'
        '<script type="application/ld+json">{broken json</script>'
        f'<script type="application/ld+json">[{json.dumps(graph["@graph"][0])},]</script>'
        '</body></html>'
    ).encode()
    record = PORT.extract(body, URL)
    data = record.fields["structured_data"]
    assert [node.get("name") or node.get("headline") for node in data] == [
        "A headline", "Ada", "A headline"
    ]
    assert data[0]["@context"] == "https://schema.org"


def test_structured_summary_skips_thick_text():
    payload = {"@type": "Article", "headline": "Headline", "description": "Desc"}
    paragraphs = " ".join(
        f"This is paragraph number {i} with plenty of ordinary words for a long article body."
        for i in range(40)
    )
    body = (
        '<html><body>'
        f'<script type="application/ld+json">{json.dumps(payload)}</script>'
        f'<article><p>{paragraphs}</p></article>'
        '</body></html>'
    ).encode()
    record = PORT.extract(body, URL)
    assert record.fields["structured_data"]
    assert "structured_summary" not in record.fields


def test_jsonld_does_not_break_extraction():
    body = (
        b'<html><head><title>Normal Page</title></head><body>'
        b'<script type="application/ld+json">not json at all</script>'
        b'<p>A normal paragraph with enough words to extract correctly here.</p>'
        b'</body></html>'
    )
    record = PORT.extract(body, URL)
    assert record.title == "Normal Page"
    assert "normal paragraph" in record.text
    assert "structured_data" not in record.fields
