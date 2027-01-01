"""SEE Stage 1: cheap commerce classification.

Pure html+url, no network and no browser: an article must classify
non_commerce and cost the pipeline nothing beyond one parse and a few
substring scans. Structured evidence (JSON-LD, microdata) always outranks
URL guessing; URL markers only break ties between commerce classes.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from lxml import etree

from crawl.see.segment import find_cards

_PRICE_RE = re.compile(r"(?:USD|EUR|GBP|CAD|AUD|[$€£¥])\s?\d[\d,]*(?:[.,]\d{1,2})?")
_URL_PRODUCT = ("/product", "/products/", "/p/", "/dp/", "/item/", "/items/")
_URL_LISTING = ("/c/", "/category", "/collections", "/listing", "/shop")
_URL_SEARCH = ("/search", "/s?q", "/query")


@dataclass(frozen=True)
class Signal:
    kind: str
    detail: str = ""


@dataclass(frozen=True)
class Classification:
    page_class: str  # product_detail | listing | search | marketplace | non_commerce
    confidence: float
    signals: tuple[Signal, ...] = field(default_factory=tuple)


def _jsonld_types(root) -> list[str]:
    types: list[str] = []
    for script in root.xpath('//script[@type="application/ld+json"]'):
        try:
            data = json.loads(script.text or "")
        except (json.JSONDecodeError, TypeError, ValueError):
            continue
        blocks = data if isinstance(data, list) else [data]
        for block in blocks:
            if isinstance(block, dict) and "@type" in block:
                t = block["@type"]
                types.extend(t if isinstance(t, list) else [t])
    return types


def classify(html: str, url: str) -> Classification:
    try:
        root = etree.HTML(html)
    except (etree.XMLSyntaxError, ValueError, TypeError):
        root = None
    if root is None:
        return Classification("non_commerce", 1.0, (Signal("empty"),))

    text = " ".join(" ".join(root.itertext()).split())
    url_l = (url or "").lower()
    types = _jsonld_types(root)
    cards = find_cards(html)
    signals: list[Signal] = []
    score = {"product_detail": 0, "listing": 0, "search": 0, "marketplace": 0}

    if any("Product" == t for t in types):
        signals.append(Signal("json_ld_product"))
        score["product_detail"] += 3
    if any(t in ("ItemList", "ItemListPage", "SearchResultsPage") for t in types):
        signals.append(Signal("json_ld_itemlist"))
        score["listing"] += 2
    if root.xpath('//*[@itemtype[contains(.,"schema.org/Product")]]'):
        signals.append(Signal("microdata_product"))
        score["product_detail"] += 3
    og = root.xpath('/html/head/meta[@property="og:type"]/@content')
    if og and og[0].lower() == "product":
        signals.append(Signal("og_type_product"))
        score["product_detail"] += 2
    if root.xpath('//*[contains(translate(text(), "ABCDEFGHIJKLMNOPQRSTUVWXYZ",'
                  ' "abcdefghijklmnopqrstuvwxyz"), "add to cart")]'):
        signals.append(Signal("add_to_cart"))
        score["product_detail"] += 1

    prices = _PRICE_RE.findall(text)
    if len(prices) >= 1 and len(text) < 200_000:
        signals.append(Signal("price_pattern", f"{len(prices)} matches"))
        score["product_detail" if len(prices) <= 2 else "listing"] += 1
    if len(cards) >= _MIN_CARD_COUNT:
        signals.append(Signal("repeated_cards", f"{len(cards)} cards"))
        score["listing"] += 3

    if any(m in url_l for m in _URL_PRODUCT):
        signals.append(Signal("url_product_marker"))
        score["product_detail"] += 2
    if any(m in url_l for m in _URL_LISTING):
        signals.append(Signal("url_listing_marker"))
        score["listing"] += 1
    if any(m in url_l for m in _URL_SEARCH):
        # a search URL outranks repeated cards AND the price-pattern listing
        # point: a search page that renders priced cards is still a search page
        signals.append(Signal("url_search_marker"))
        score["search"] += 5
    if "/marketplace" in url_l:
        signals.append(Signal("url_marketplace_marker"))
        score["marketplace"] += 2
    if cards and "/marketplace" in url_l:
        score["marketplace"] += 1

    best = max(score, key=lambda k: score[k])
    total = sum(score.values())
    if total == 0:
        return Classification("non_commerce", 1.0, tuple(signals))
    confidence = round(score[best] / total, 2)
    return Classification(best, confidence, tuple(signals))


_MIN_CARD_COUNT = 4
