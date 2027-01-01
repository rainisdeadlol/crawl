"""SEE pipeline hook: commerce pages gain a `see` field, everything else
ships nothing.

Wired at the page-type boundary in crawl.pipeline. Two gates keep the cost
and the false-positive rate near zero (measured census, 234 pages):

- Prescreen: raw substring scans (price pattern + a structured-evidence or
  URL marker) run BEFORE any parse. Pages failing it never reach the
  classifier - the measured full-classifier cost on general pages was
  median 20 ms / max 267 ms, and 93.6% of a general corpus would have
  misfired without the prescreen (articles mention prices and carry
  card-like link grids).
- Ship gate: a page that classifies commerce but yields no record with a
  price AND a title ships nothing. A false-positive listing must never
  inject empty product entities into results.

CRAWL_SEE=0 disables the hook entirely (registered in appconfig).
"""
from __future__ import annotations

import dataclasses
import re

from crawl.appconfig import env_flag
from crawl.see.classifier import classify
from crawl.see.entities import extract_products

# Prescreen: the cheapest possible evidence scan on the RAW string, before
# any parse. One price-like token AND one commerce-context token.
_PRICE_SCAN = re.compile(r"(?:USD|EUR|GBP|CAD|AUD|[$€£¥])\s?\d")
# Body context = document-owned evidence only. Link strings (href="/shop...")
# are NOT document evidence: measured census v3, 72/200 general pages carry a
# shop link in their menus and misfired on them (p90 119 ms of classify cost).
_BODY_CONTEXT_SCAN = re.compile(
    r'"@type"\s*:\s*"[^"]*(?:Product|ItemList|SearchResults|CollectionPage)'
    r'|itemtype="[^"]*schema\.org/Product'
    r'|og:type"\s*content="\s*product'
    r"|add to cart",
    re.IGNORECASE,
)
# The page's OWN URL is a real commerce signal (path markers).
_URL_CONTEXT_SCAN = re.compile(
    r"/product|/products/|/dp/|/item/|/collections|/shop|/c/",
    re.IGNORECASE,
)
# Byte twins for the pipeline path: the raw body is scanned before ANY
# decode, so non-commerce pages never pay the charset decode either.
# NOTE (measured census v2/v3): loose tokens like bare `application/ld+json`,
# `itemtype`, `og:type` fire on every news page with schema.org Article
# markup (93.6% false-positive rate, p90 125 ms), and URL-like strings in
# the BODY (menu links) misfired 72/200 - the body tokens below require
# PRODUCT-shaped evidence, and URL markers apply to the page's own URL.
_PRICE_SCAN_B = re.compile(
    rb"(?:USD|EUR|GBP|CAD|AUD|\x24|\xe2\x82\xac|\xc2\xa3|\xc2\xa5)\s?\d"
)
_BODY_CONTEXT_SCAN_B = re.compile(
    rb'"@type"\s*:\s*"[^"]*(?:Product|ItemList|SearchResults|CollectionPage)'
    rb'|itemtype="[^"]*schema\.org/Product'
    rb'|og:type"\s*content="\s*product'
    rb"|add to cart",
    re.IGNORECASE,
)
_CONTEXT_KEYWORDS = (b"product", b"itemlist", b"searchresults", b"collectionpage")


def _body_context_hit(head: bytes) -> bool:
    """Document-owned commerce evidence, memchr-cheap (measured: the regex
    form of this check cost 2-4 ms per 64 KB head on backtracking; the
    find-based form is ~30 us). One '@type' hit inspects a 160-char window."""
    if b"add to cart" in head.lower():
        return True
    for needle in (b'"@type"', b"itemtype=", b"og:type"):
        start = 0
        while True:
            i = head.find(needle, start)
            if i < 0:
                break
            chunk = head[i:i + 160].lower()
            if needle == b'"@type"':
                # exact type token, not a keyword anywhere in the object: a
                # BreadcrumbList's {"@type": "ListItem", "name": "Products"}
                # must not pass (measured false-pass class)
                colon = chunk.find(b":")
                if colon >= 0:
                    rest = chunk[colon + 1:].lstrip()
                    if rest.startswith(b'"') and b'"' in rest[1:]:
                        token = rest[1:rest.index(b'"', 1)]
                        if token in _CONTEXT_KEYWORDS:
                            return True
            elif needle == b"itemtype=":
                if b"schema.org/product" in chunk:
                    return True
            else:
                if b"content=\"product" in chunk or b"content='product" in chunk:
                    return True
            start = i + 1
    return False
_URL_CONTEXT_SCAN_B = re.compile(
    rb"/product|/products/|/dp/|/item/|/collections|/shop|/c/", re.IGNORECASE
)
# Bodies above this bound skip SEE entirely: classify+extract on a multi-MB
# document costs more than the extraction it rides (618 ms measured on a
# 1.8 MB page; the same 1.5 MB bound caps extract_route_data).
_SEE_MAX_BODY_BYTES = 1_500_000


def see_enrich_bytes(fields: dict, body: bytes, url: str) -> None:
    """The pipeline entry: prescreen the RAW bytes, decode only on a pass.

    A non-commerce page pays two C-level substring scans and nothing else;
    decode/classify/extract run only on pages the prescreen flags.
    """
    if not env_flag("CRAWL_SEE", True):
        return
    if not body or len(body) > _SEE_MAX_BODY_BYTES or len(body) < 40:
        return
    # Context first on a 64 KB head window (ld+json/itemtype/og all live in
    # <head>) plus the URL; only a context pass pays the full-body price
    # scan. Non-commerce cost: one bounded C scan + one URL scan.
    if not (
        _URL_CONTEXT_SCAN_B.search((url or "").encode("utf-8", "replace"))
        or _body_context_hit(body[:65536])
    ):
        return
    if not _PRICE_SCAN_B.search(body):
        return
    # The body was already charset-decoded once for extraction; for the
    # enrichment pass a replace-decode is right (a mis-decoded character
    # never flips price digits, and the classifier handles garbage).
    see_enrich(fields, body.decode("utf-8", "replace"), url)


def see_enrich(fields: dict, html: str, url: str) -> None:
    """Attach fields['see'] on commerce pages; no-op otherwise. Never raises."""
    if not env_flag("CRAWL_SEE", True):
        return
    if not html or len(html) < 40:
        return
    if not _PRICE_SCAN.search(html):
        return
    # commerce context may live in the URL (path markers) or the document
    if not (_URL_CONTEXT_SCAN.search(url or "") or _BODY_CONTEXT_SCAN.search(html)):
        return
    try:
        cls = classify(html, url)
        if cls.page_class == "non_commerce":
            return
        records = extract_products(html, url)
        products = []
        for record in records:
            # Ship gate: a record needs price AND title evidence to exist,
            # and a product_detail record must carry STRUCTURED provenance.
            # DOM-only evidence on a product_detail is the article-with-a-
            # price false positive (a /product URL plus "$129.00" in prose):
            # measured on the census corpus, so only listings (where the
            # repeated-card container IS the evidence) may ship DOM records.
            if "price" not in record.fields or "title" not in record.fields:
                continue
            if (
                record.page_class == "product_detail"
                and record.fields["price"].source == "dom_card"
            ):
                continue
            products.append({
                "page_class": record.page_class,
                "fields": {
                    name: dataclasses.asdict(evidence)
                    for name, evidence in record.fields.items()
                },
            })
        if not products:
            return
        fields["see"] = {
            "page_class": cls.page_class,
            "confidence": cls.confidence,
            "products": products,
        }
    except Exception:  # noqa: BLE001 - enrichment must never fail a crawl
        return
