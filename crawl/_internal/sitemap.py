"""Minimal sitemap / sitemap-index / RSS / Atom document parser. Stdlib only.

Replaces ultimate-sitemap-parser (GPL-3.0-or-later): the engine only ever used
one document's page URLs and child sitemap URLs. Recursion, fetching, size
caps, and same-origin guards live in DiscoveryPort; this module parses one
document and bounds gzip output. Tag matching is namespace-agnostic because
real sitemaps carry the sitemaps.org 0.9 namespace, a prefixed variant, or
none at all.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
import zlib

__all__ = ["InvalidSitemap", "SitemapDocument", "gunzip", "sitemap_from_str"]


class InvalidSitemap(ValueError):
    """The document is not a parseable sitemap, index, RSS or Atom feed."""


class _Entry:
    __slots__ = ("url",)

    def __init__(self, url: str) -> None:
        self.url = url


class SitemapDocument:
    """One document's page URLs and child sitemap URLs."""

    __slots__ = ("pages", "sub_sitemaps")

    def __init__(self) -> None:
        self.pages: list[_Entry] = []
        self.sub_sitemaps: list[_Entry] = []


def _local(tag: object) -> str:
    # '{namespace}name' -> 'name'; a comment or PI yields a non-str tag.
    return tag.rpartition("}")[2] if isinstance(tag, str) else ""


def _loc(element: ET.Element) -> str:
    for child in element:
        if _local(child.tag) == "loc" and child.text:
            return child.text.strip()
    return ""


def _link(element: ET.Element) -> str:
    for child in element:
        if _local(child.tag) == "link":
            href = child.get("href")
            if href:
                return href.strip()
            if child.text:
                return child.text.strip()
    return ""


def sitemap_from_str(text: str) -> SitemapDocument:
    """Parse one sitemap/index/RSS/Atom document; raises InvalidSitemap otherwise.

    DOCTYPE is rejected outright: sitemaps, RSS and Atom carry no DTD, and a
    DTD is the only way to declare the internal entities behind billion-laughs
    expansion (stdlib ElementTree does not resolve external entities, so XXE is
    not reachable; entity-declaration bombs are, and this closes the door).
    Callers bound the document bytes before this runs (DiscoveryPort
    max_doc_bytes).
    """
    if re.search(r"<!\s*doctype", text, re.IGNORECASE):
        raise InvalidSitemap("DTDs are not part of sitemap documents")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise InvalidSitemap(f"unparseable sitemap document: {exc}") from exc
    doc = SitemapDocument()
    kind = _local(root.tag)
    if kind in ("urlset", "sitemapindex", "rss", "feed"):
        for element in root.iter():
            tag = _local(element.tag)
            if tag == "url":
                loc = _loc(element)
                if loc:
                    doc.pages.append(_Entry(loc))
            elif tag == "sitemap":
                loc = _loc(element)
                if loc:
                    doc.sub_sitemaps.append(_Entry(loc))
            elif tag == "item":
                link = _link(element)
                if link:
                    doc.pages.append(_Entry(link))
            elif tag == "entry":
                link = _link(element)
                if link:
                    doc.pages.append(_Entry(link))
        return doc
    raise InvalidSitemap(f"not a sitemap document: root element is {kind!r}")


def gunzip(data: bytes, max_output_bytes: int) -> bytes:
    """Bounded gzip decompression: refuses streams that exceed the output cap.

    zlib's decompressobj consumes in bounded slices so a 1 KB gzip bomb cannot
    expand to memory sized by the attacker; the cap check runs per slice.
    """
    dec = zlib.decompressobj(31)  # 31: detect and decode the gzip wrapper
    try:
        out = bytearray()
        for start in range(0, len(data) + 1, 65536):
            piece = data[start:start + 65536]
            out += dec.decompress(piece, min(65536, max_output_bytes - len(out) + 1))
            while len(out) <= max_output_bytes:
                part = dec.decompress(b"", min(65536, max_output_bytes - len(out) + 1))
                if not part:
                    break
                out += part
            if len(out) > max_output_bytes:
                raise ValueError(f"gzip output exceeds {max_output_bytes} bytes")
            if dec.eof:
                break
    except zlib.error as exc:
        raise ValueError(f"corrupt gzip stream: {exc}") from exc
    if not dec.eof:
        raise ValueError("truncated gzip stream")
    return bytes(out)
