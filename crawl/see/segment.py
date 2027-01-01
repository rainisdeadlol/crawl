"""SEE Stage 3: listing segmentation by repeated-subtree alignment.

Siblings that render one product each share a tag skeleton regardless of
their text, so a text-free signature per child clusters product cards.
The largest cluster of >=4 identically-shaped siblings is the listing.
Nav menus, facet rails and footers never reach 4 identical shapes at one
parent in a real listing, which is what keeps them out without any
host-specific rules.
"""
from __future__ import annotations

from lxml import etree

_MIN_CLUSTER = 4
_SIGNATURE_DEPTH = 3


def _signature(el: etree._Element, depth: int = _SIGNATURE_DEPTH) -> tuple:
    """Text-free shape of a subtree: tag names in document order, capped deep."""
    if depth <= 0 or not isinstance(el.tag, str):
        return ()
    head = (el.tag,)
    for child in el:
        head = head + _signature(child, depth - 1)[:12]
    return head[:24]


def find_cards(html: str) -> list[etree._Element]:
    """Return the product-card elements of a listing page, in document order."""
    try:
        root = etree.HTML(html)
    except (etree.XMLSyntaxError, ValueError, TypeError):
        return []
    if root is None:
        return []
    best: list[etree._Element] = []
    for parent in root.iter():
        if not isinstance(parent.tag, str):
            continue
        clusters: dict[tuple, list] = {}
        for child in parent:
            if not isinstance(child.tag, str):
                continue
            clusters.setdefault(_signature(child), []).append(child)
        for members in clusters.values():
            if len(members) > len(best) and len(members) >= _MIN_CLUSTER:
                best = members
    return best
