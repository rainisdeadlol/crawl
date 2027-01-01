"""SEE v0: Structured E-commerce Extraction Engine (stages 1, 3, 4).

Stage 1 classifies a page cheaply (no network, no browser) so non-commerce
pages pay nothing. Stage 3 segments listings into repeated product cards
(DEPTA-style structural alignment, text-free signatures). Stage 4 rebuilds
product entities strictly inside each card's own subtree: evidence never
crosses a card boundary, so prices and images can never be attached to the
wrong product. Every field ships {value, source, confidence} provenance.

Deliberately NOT built here (see eval/research/below-zero-see-v0.md):
application-state/API lanes, browser intelligence, visual OCR, and
cross-card reconciliation rules.
"""
from crawl.see.classifier import Classification, Signal, classify
from crawl.see.entities import Evidence, ProductRecord, extract_products
from crawl.see.segment import find_cards

__all__ = [
    "Classification",
    "Signal",
    "Evidence",
    "ProductRecord",
    "classify",
    "find_cards",
    "extract_products",
]

# Backwards-friendly alias used by the tests.
segment = find_cards
