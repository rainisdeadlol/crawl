"""Regression: lxml floor must not ship CSS/JS as page text."""
from __future__ import annotations

from crawl.adapters.extract import TrafilaturaExtractPort

CSS = ".Modal-modalBackground{background:#000000b3;height:100%}" * 300
SCRIPT = "function triggerInterstitialChallenge(){var xhr=new XMLHttpRequest();}" * 200
ARTICLE = (
    "A key early investor sold the last of its shares and reduced its stake. "
    "The filing was made after the market closed on Friday afternoon."
)


def test_lxml_floor_drops_style_and_script_noise() -> None:
    body = (
        "<html><head><style>"
        + CSS
        + "</style><script>"
        + SCRIPT
        + "</script></head><body><h1>Market filing</h1><p>"
        + ARTICLE
        + "</p></body></html>"
    ).encode()

    result = TrafilaturaExtractPort().extract(body, "https://example.test/article")

    assert "Modal-modalBackground" not in result.text
    assert ARTICLE in result.text


def test_jsonld_script_is_not_shipped_as_text():
    payload = "{\"@context\":\"https://schema.org\",\"@type\":\"NewsArticle\"}" * 200
    body = (
        "<html><head><script type=\"application/ld+json\">"
        + payload
        + "</script></head><body><h1>Market filing</h1><p>"
        + ARTICLE
        + "</p></body></html>"
    ).encode()

    result = TrafilaturaExtractPort().extract(body, "https://example.test/article")

    assert "schema.org" not in result.text
    assert ARTICLE in result.text


PRODUCT = (
    "Womens Morrell Fleck Sweater. Made with recycled materials. "
    "Relaxed fit, crew neckline, ribbed cuffs. Free shipping over $100. "
    "Available in mauve fleck. Add to cart. Customer reviews and size guide."
)


def test_lxml_floor_prefers_visible_body_over_runtime_script():
    runtime = "function bootstrap(){var a=1;return a;}" * 1000
    body = (
        "<html><head><title>Morrell Sweater</title><script>"
        + runtime
        + "</script></head><body><main><h1>Morrell Sweater</h1><p>"
        + PRODUCT
        + "</p></main></body></html>"
    ).encode()
    result = TrafilaturaExtractPort().extract(body, "https://example.test/products/sweater")
    assert PRODUCT in result.text
    assert "bootstrap" not in result.text


def test_lxml_floor_keeps_script_text_for_script_only_spa():
    route = "window.__ROUTE_DATA__={title:'Sparse SPA',body:'Recovered route text'};" * 100
    body = (
        "<html><head><title>Sparse SPA</title></head><body><div id='root'></div>"
        "<script>" + route + "</script></body></html>"
    ).encode()
    result = TrafilaturaExtractPort().extract(body, "https://example.test/app")
    assert "Recovered route text" in result.text
