"""SEE Stage 4: entity reconstruction, strictly container-scoped.

Every field is read from inside one product card's own subtree (or from the
page's JSON-LD on a product-detail page), so evidence can never be attached
to the wrong product. Structured sources outrank DOM scraping: on a
product-detail page the JSON-LD name/price/currency win over any matching
DOM text. Provenance ({value, source, confidence}) rides on every field.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from urllib.parse import urljoin

from lxml import etree

from crawl.see.classifier import Classification, classify
from crawl.see.segment import find_cards

_PRICE_RE = re.compile(
    r"(USD|EUR|GBP|CAD|AUD|[$€£¥])\s?(\d[\d,]*(?:[.,]\d{1,2})?)")


@dataclass(frozen=True)
class Evidence:
    value: str
    source: str
    confidence: float


@dataclass(frozen=True)
class ProductRecord:
    page_class: str
    fields: dict[str, Evidence] = field(default_factory=dict)


def _jsonld_product(root) -> dict | None:
    for script in root.xpath('//script[@type="application/ld+json"]'):
        try:
            data = json.loads(script.text or "")
        except (json.JSONDecodeError, TypeError, ValueError):
            continue
        for block in data if isinstance(data, list) else [data]:
            if isinstance(block, dict) and block.get("@type") == "Product":
                return block
    return None


def _leaf_texts(el) -> list[str]:
    out = []
    for node in el.iter():
        if not isinstance(node.tag, str):
            continue
        if len(node) == 0 and node.text and node.text.strip():
            out.append(node.text.strip())
    return out


def _card_fields(card, base_url: str) -> dict[str, Evidence]:
    fields: dict[str, Evidence] = {}
    heading = card.xpath(".//h1//text() | .//h2//text() | .//h3//text() "
                         "| .//h4//text()")
    if heading:
        fields["title"] = Evidence(heading[0].strip(), "dom_card", 0.7)
    else:
        anchors = [a for a in card.xpath(".//a") if (a.text or "").strip()]
        if anchors:
            best = max(anchors, key=lambda a: len(a.text.strip()))
            fields["title"] = Evidence(best.text.strip(), "dom_card", 0.5)
    for node in card.iter():
        if not isinstance(node.tag, str) or node.text is None:
            continue
        m = _PRICE_RE.search(node.text or "")
        if m:
            fields["price"] = Evidence(m.group(2).strip(), "dom_card", 0.85)
            fields["currency"] = Evidence(m.group(1), "dom_card", 0.85)
            break
    img = card.xpath(".//img/@src | .//img/@data-src")
    if img:
        fields["image"] = Evidence(img[0].strip(), "dom_card", 0.9)
    link = card.xpath(".//a/@href")
    if link:
        fields["url"] = Evidence(urljoin(base_url, link[0].strip()),
                                 "dom_card", 0.8)
    sku = card.xpath(".//*[@data-sku]/@data-sku | .//*[@itemprop='sku']/text()")
    if sku:
        fields["sku"] = Evidence(sku[0].strip(), "dom_card", 0.9)
    return fields


def extract_products(html: str, url: str) -> list[ProductRecord]:
    c: Classification = classify(html, url)
    if c.page_class == "non_commerce":
        return []
    try:
        root = etree.HTML(html)
    except (etree.XMLSyntaxError, ValueError, TypeError):
        root = None
    if root is None:
        return []

    if c.page_class == "product_detail":
        block = _jsonld_product(root)
        if block:
            fields: dict[str, Evidence] = {}
            if block.get("name"):
                fields["title"] = Evidence(str(block["name"]), "json_ld", 0.95)
            offers = block.get("offers") or {}
            offers = offers[0] if isinstance(offers, list) and offers else offers
            if isinstance(offers, dict):
                if offers.get("price") is not None:
                    fields["price"] = Evidence(str(offers["price"]),
                                               "json_ld", 0.95)
                if offers.get("priceCurrency"):
                    fields["currency"] = Evidence(str(offers["priceCurrency"]),
                                                  "json_ld", 0.95)
                if offers.get("sku"):
                    fields["sku"] = Evidence(str(offers["sku"]), "json_ld", 0.95)
            if block.get("image"):
                image = block["image"]
                image = image[0] if isinstance(image, list) else image
                fields["image"] = Evidence(str(image), "json_ld", 0.9)
            return [ProductRecord("product_detail", fields)]
        cards = [root]
        source_class = "product_detail"
    else:
        cards = find_cards(html)
        source_class = c.page_class

    records = []
    for card in cards:
        fields = _card_fields(card, url or "")
        if "title" in fields or "price" in fields:
            records.append(ProductRecord(source_class, fields))
    return records
