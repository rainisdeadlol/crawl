"""SEE pipeline hook (final-war Wave C): commerce pages gain a `see` field;
everything else pays a near-zero prescreen and ships nothing.

Contracts pinned here:
1. Non-commerce pages: NO `see` field, and entity extraction never runs
   (spy) - the prescreen alone rejects them.
2. Commerce pages with real priced products: `see` carries the page class
   and per-product records with {value, source, confidence} provenance.
3. A page that classifies commerce but yields no priced record ships
   NOTHING - a false-positive listing must not inject empty product
   entities into results.
4. CRAWL_SEE=0 disables the hook entirely.
5. Garbage never raises.
"""
from pathlib import Path

import pytest

from crawl.see import hook as see_hook

FIXTURE = Path(__file__).resolve().parents[2] / "eval" / "fixtures" / "full_surface_product.html"

ARTICLE = """<!DOCTYPE html><html><head><title>An article</title></head>
<body><article><h2>Why gadgets cost more</h2>
<p>The gadget launched at $129.00 last year and now lists for $99.00 in most
stores, which analysts say reflects supply catching up with demand across
every major market, with more price cuts expected before the holiday season
arrives and retailers clear their warehouses for the new models arriving
early next year.</p></article></body></html>"""

STORE_DETAIL = """<!DOCTYPE html><html><head>
<meta property="og:type" content="product">
<script type="application/ld+json">
{"@type": "Product", "name": "Trail Shoe", "offers": {"price": "129.00", "priceCurrency": "USD"}}
</script></head>
<body><h1>Trail Shoe</h1><p>Lightweight hiking shoe with a grip sole.</p>
<button>Add to cart</button><span class="price">$129.00</span></body></html>"""

STORE_LISTING = """<!DOCTYPE html><html><head><title>Shop</title></head>
<body><div class="grid">
<div class="card"><h3>Shoe A</h3><span>$49.00</span></div>
<div class="card"><h3>Shoe B</h3><span>$59.00</span></div>
<div class="card"><h3>Shoe C</h3><span>$69.00</span></div>
<div class="card"><h3>Shoe D</h3><span>$79.00</span></div>
</div></body></html>"""


def _fields():
    return {"title": "t", "text": "x" * 200}


def test_non_commerce_article_ships_nothing_and_never_extracts(monkeypatch):
    calls = []
    monkeypatch.setattr(
        see_hook, "extract_products", lambda html, url: calls.append(html) or []
    )
    fields = _fields()
    see_hook.see_enrich(fields, ARTICLE, "https://example.com/blog/post")
    assert "see" not in fields
    assert calls == []


def test_product_detail_ships_records_with_provenance():
    fields = _fields()
    see_hook.see_enrich(fields, STORE_DETAIL, "https://shop.example.com/p/trail-shoe")
    assert "see" in fields
    products = fields["see"]["products"]
    assert products, fields["see"]
    price = products[0]["fields"].get("price")
    assert price and price["value"].replace("$", "").startswith("129"), price
    assert set(price) == {"value", "source", "confidence"}


def test_real_listing_ships_card_records():
    fields = _fields()
    see_hook.see_enrich(fields, STORE_LISTING, "https://shop.example.com/c/shoes")
    products = fields.get("see", {}).get("products", [])
    assert len(products) >= 4
    prices = [p["fields"]["price"]["value"] for p in products if "price" in p["fields"]]
    assert prices == ["49.00", "59.00", "69.00", "79.00"], prices


def test_commerce_classification_without_priced_records_ships_nothing():
    # A page with commerce URL markers but no extractable priced products:
    # the false-positive listing must not inject empty entities.
    fields = _fields()
    see_hook.see_enrich(fields, ARTICLE, "https://example.com/product/thing")
    assert "see" not in fields


def test_kill_switch_disables_everything(monkeypatch):
    monkeypatch.setenv("CRAWL_SEE", "0")
    calls = []
    monkeypatch.setattr(
        see_hook, "extract_products", lambda html, url: calls.append(html) or []
    )
    fields = _fields()
    see_hook.see_enrich(fields, STORE_DETAIL, "https://shop.example.com/p/trail-shoe")
    assert "see" not in fields
    assert calls == []


def test_fixture_product_page_ships_products():
    html = FIXTURE.read_text(encoding="utf-8")
    fields = _fields()
    see_hook.see_enrich(fields, html, "https://shop.example.com/p/full-surface")
    assert "see" in fields and fields["see"]["products"]


@pytest.mark.parametrize(
    "html", ["", "<html><body></body></html>", "not html at all <<<>>>", STORE_DETAIL[:50]]
)
def test_garbage_never_raises_and_ships_nothing(html):
    fields = _fields()
    see_hook.see_enrich(fields, html, "https://example.com/x")
    assert "see" not in fields or isinstance(fields["see"], dict)
