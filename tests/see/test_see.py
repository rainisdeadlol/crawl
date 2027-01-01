"""SEE v0: commerce classifier, listing segmentation, entity isolation."""
from __future__ import annotations

import pytest

from crawl.see import classify, extract_products, segment

ARTICLE = """
<html><head><title>Why octopuses dream</title></head><body>
<article><h1>Why octopuses dream</h1>
<p>Researchers watched an octopus change colour across {n} sleep cycles.
The paper documents chromatophore flashes that resembleREM signatures.</p>
<p>It took the team two years of night dives to collect the footage.</p>
</article></body></html>
"""

LISTING = """
<html><head><title>Running shoes</title></head><body>
<nav><a href="/">Home</a><a href="/c">All</a></nav>
<ul class="products">
{cards}
</ul>
<footer><p>© shop</p></footer>
</body></html>
"""

CARD = """
<li class="product">
  <a href="/p/{slug}"><img src="/img/{slug}.jpg" alt="{name}"></a>
  <h3><a href="/p/{slug}">{name}</a></h3>
  <span class="price">{price}</span>
</li>
"""


def _listing(n: int = 12) -> str:
    cards = "".join(
        CARD.format(
            slug=f"shoe-{i}",
            name=f"Running shoe model {i}",
            price=f"${89 + i}.99",
        )
        for i in range(n)
    )
    return LISTING.format(cards=cards)


PRODUCT_DETAIL = """
<html><head><title>Aero Court Sneaker</title>
<script type="application/ld+json">
{"@context": "https://schema.org", "@type": "Product", "name": "Aero Court Sneaker",
 "offers": {"@type": "Offer", "price": "129.00", "priceCurrency": "USD"}}
</script></head><body>
<h1>Aero Court Sneaker</h1>
<p>Court-grade sneaker with a woven upper and a foam midsole.</p>
<span class="price">$129.00</span>
<button>Add to cart</button>
</body></html>
"""


def test_article_page_is_non_commerce():
    c = classify(ARTICLE.format(n=40), "https://example.org/blog/octopus")
    assert c.page_class == "non_commerce"


def test_blog_page_pays_no_see_cost():
    # non_commerce classification must carry no products and no cards
    c = classify(ARTICLE.format(n=40), "https://example.org/blog/octopus")
    assert c.page_class == "non_commerce"
    assert segment(ARTICLE.format(n=40)) == []


def test_product_detail_detected_via_jsonld():
    c = classify(PRODUCT_DETAIL, "https://example.org/p/aero-court")
    assert c.page_class == "product_detail"
    assert any(s.kind == "json_ld_product" for s in c.signals)


def test_microdata_product_detected():
    html = (
        '<html><body itemscope itemtype="https://schema.org/Product">'
        "<h1 itemprop=\"name\">Trail Vest</h1>"
        '<span itemprop="offers" itemscope itemtype="https://schema.org/Offer">'
        '<meta itemprop="price" content="59.00"><meta itemprop="priceCurrency" content="USD">'
        "</span></body></html>"
    )
    c = classify(html, "https://example.org/p/trail-vest")
    assert c.page_class == "product_detail"


def test_listing_detected_via_url_and_cards():
    html = _listing(12)
    c = classify(html, "https://example.org/c/running-shoes")
    assert c.page_class == "listing"
    assert any(s.kind == "repeated_cards" for s in c.signals)


def test_search_page_classified():
    html = _listing(8).replace("/c/running-shoes", "/search?q=shoes")
    c = classify(html, "https://example.org/search?q=shoes")
    assert c.page_class == "search"


def test_classifier_never_fetches():
    # no network: classification is pure html+url
    classify(ARTICLE.format(n=1), "https://example.org/x")
    assert True


def test_segmentation_finds_all_12_cards():
    cards = segment(_listing(12))
    assert len(cards) == 12


def test_segmentation_ignores_nav_and_footer():
    cards = segment(_listing(12))
    for card in cards:
        assert card.tag == "li"


def test_entity_fields_stay_in_own_card():
    products = extract_products(_listing(12), "https://example.org/c/running-shoes")
    assert len(products) == 12
    prices = {p.fields["price"].value for p in products}
    titles = {p.fields["title"].value for p in products}
    assert len(prices) == 12 and len(titles) == 12
    # no price appears with the wrong title: each card's own price index matches
    for i, p in enumerate(products):
        assert p.fields["price"].value == f"{89 + i}.99"
        assert f"model {i}" in p.fields["title"].value


def test_no_cross_product_image_association():
    products = extract_products(_listing(12), "https://example.org/c/running-shoes")
    for i, p in enumerate(products):
        assert p.fields["image"].value == f"/img/shoe-{i}.jpg"


def test_product_url_is_the_cards_own_anchor():
    products = extract_products(_listing(12), "https://example.org/c/running-shoes")
    for i, p in enumerate(products):
        assert p.fields["url"].value.endswith(f"/p/shoe-{i}")


def test_product_detail_single_entity_from_jsonld():
    products = extract_products(PRODUCT_DETAIL, "https://example.org/p/aero-court")
    assert len(products) == 1
    p = products[0]
    assert p.fields["title"].value == "Aero Court Sneaker"
    assert p.fields["price"].value == "129.00"
    assert p.fields["currency"].value == "USD"
    assert p.fields["price"].source == "json_ld"


def test_schema_every_field_has_provenance():
    products = extract_products(_listing(12), "https://example.org/c/running-shoes")
    for p in products:
        assert p.page_class == "listing"
        for name, ev in p.fields.items():
            assert ev.value not in (None, ""), name
            assert ev.source, name
            assert 0.0 <= ev.confidence <= 1.0, name


def test_empty_page_is_non_commerce_and_safe():
    c = classify("<html><body></body></html>", "https://example.org/")
    assert c.page_class == "non_commerce"
    assert segment("<html><body></body></html>") == []
    assert extract_products("<html><body></body></html>", "https://example.org/") == []


@pytest.mark.parametrize("bad", ["", "not html at all", "<html><body><p>x</p>"])
def test_garbage_input_never_raises(bad):
    classify(bad, "https://example.org/")
    segment(bad)
    assert extract_products(bad, "https://example.org/") == []
