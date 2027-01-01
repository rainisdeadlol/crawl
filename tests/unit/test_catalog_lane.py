"""Catalog supplement lane: type-gated chrome cut on repeated-card pages.

The lane is live only for non-article/documentation classifier types, and a
swap must survive the length floor. Fixtures are structural, no site CSS.
"""

from __future__ import annotations

import crawl.adapters.extract as extract_adapter
from crawl._internal.classifier import classify
from crawl.adapters.extract import TrafilaturaExtractPort

_ARTICLE_URL = "https://blog.example/article/story"
_DOC_URL = "https://docs.example/guide/setup"
_STATIC_URL = "https://shop.example/products/list"


def _chrome_heavy_page() -> bytes:
    """A card page whose extraction is dominated by nav and facets."""
    nav = "".join(
        f'<a href="/c/{i}">category section {i} department label</a>' for i in range(40)
    )
    cards = "".join(
        f'<a href="/p/{i}"><span>widget model {i} premium product name</span>'
        f"<span>price {i} dollars rating {i}</span></a>"
        for i in range(4)
    )
    facets = "".join(
        f"<label><input type=\"checkbox\"> color option {i}</label>" for i in range(8)
    )
    return (
        "<html><head><title>Shop</title></head><body>"
        f"<nav>{nav}</nav>"
        "<main>"
        '<ol class="breadcrumb"><li><a href="/">Home</a></li>'
        '<li><a href="/shop">Shop</a></li></ol>'
        f'<div class="grid">{cards}</div>'
        f'<aside><div class="facet"><select><option>Sort</option>'
        f"<option>Price</option></select>{facets}</div></aside>"
        "</main>"
        f"<footer>{' '.join(f'link {i}' for i in range(40))}</footer>"
        "</body></html>"
    ).encode()


def test_strip_catalog_boilerplate_removes_structure_not_content() -> None:
    html = _chrome_heavy_page().decode()
    out = extract_adapter._strip_catalog_boilerplate(html)

    assert "category section 7" not in out, "nav must go"
    assert "color option 3" not in out, "facet rail must go"
    assert "Sort" not in out, "sort dropdown must go"
    assert "Home" not in out, "breadcrumb must go"
    assert "widget model 2" in out, "card content must stay"


def test_static_card_page_is_lane_eligible() -> None:
    body = _chrome_heavy_page()
    html = body.decode()
    port = TrafilaturaExtractPort()
    once = port._extract_once(body, _STATIC_URL)
    document = extract_adapter._parse(html)

    assert document is not None
    assert extract_adapter._chrome_ratio(document, once.text) > extract_adapter._CATALOG_CHROME_RATIO
    assert classify(_STATIC_URL)["page_type"] not in extract_adapter._CATALOG_NON_LANE_TYPES


def test_catalog_lane_is_byte_identical_for_article_and_documentation(monkeypatch) -> None:
    body = _chrome_heavy_page()
    port = TrafilaturaExtractPort()
    # Open the floor so a rejected length check cannot make this vacuous:
    # the only thing that may block the swap is the type gate.
    monkeypatch.setattr(extract_adapter, "_CATALOG_LEN_ALPHA", 0.0)

    for url in (_ARTICLE_URL, _DOC_URL):
        assert classify(url)["page_type"] in extract_adapter._CATALOG_NON_LANE_TYPES
        assert port.extract(body, url) == port._extract_once(body, url)


def test_catalog_lane_swaps_a_chrome_dominated_static_page(monkeypatch) -> None:
    body = _chrome_heavy_page()
    port = TrafilaturaExtractPort()
    monkeypatch.setattr(extract_adapter, "_CATALOG_LEN_ALPHA", 0.0)

    assert port.extract(body, _STATIC_URL) != port._extract_once(body, _STATIC_URL)


def test_catalog_lane_skips_a_malformed_url() -> None:
    body = _chrome_heavy_page()
    port = TrafilaturaExtractPort()

    assert port.extract(body, "http://[bad") == port._extract_once(body, "http://[bad")


def test_catalog_lane_length_floor_rejects_a_gutted_swap() -> None:
    body = _chrome_heavy_page()
    port = TrafilaturaExtractPort()
    stripped = extract_adapter._strip_catalog_boilerplate(body.decode())
    swapped = port._extract_once(stripped.encode(), _STATIC_URL)
    once = port._extract_once(body, _STATIC_URL)

    assert len(swapped.text) < extract_adapter._CATALOG_LEN_ALPHA * len(once.text)
    assert port.extract(body, _STATIC_URL) == once


def test_chrome_ratio_is_not_recomputed_when_the_record_is_unchanged(monkeypatch) -> None:
    port = TrafilaturaExtractPort()
    calls: list[str] = []
    real = extract_adapter._chrome_ratio

    def counting(document, text, chrome_text=None):
        calls.append(text)
        return real(document, text, chrome_text)

    monkeypatch.setattr(extract_adapter, "_chrome_ratio", counting)
    plain = (
        b"<html><head><title>Plain</title></head><body><article><p>"
        b"The harbor crane lifted a copper kettle onto the shipping manifest table. "
        b"Nine lanterns burned along the pier while the tide pulled at the moorings. "
        b"A mechanic tightened the flywheel, then measured the gap with a brass gauge."
        b"</p></article></body></html>"
    )
    port.extract(plain, _STATIC_URL)
    assert len(calls) == 1, "the trim check reuses the ratio when no swap replaced the record"
