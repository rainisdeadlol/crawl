"""ContentTree: normalized content-tree extraction core (experimental).

Our own representation, handlers and walk, inspired by the architecture of
rs-trafilatura's handler pipeline but written independently. Kill switch:
``CRAWL_TREE_EXTRACT`` (unset/0 = off, "listing" = the first vertical slice:
repeated-item aggregation, gated by structure only).
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Literal

import lxml.html

from crawl import appconfig

BlockKind = Literal["p", "h", "li", "quote", "table", "code", "img"]

# Elements that are never content on any page type we support.
DROP_TAGS = frozenset({"script", "style", "noscript", "svg", "nav", "footer", "aside", "form", "button", "select", "iframe", "template"})
# Tags a handler turns into a block.
BLOCK_TAGS: Mapping[str, BlockKind] = MappingProxyType(
    {"p": "p", "h1": "h", "h2": "h", "h3": "h", "h4": "h", "h5": "h", "h6": "h",
     "li": "li", "blockquote": "quote", "pre": "code", "table": "table", "img": "img"})
MIN_BLOCK_CHARS = 20


def tree_mode() -> str:
    """The active slice name, or '' when the core is off."""
    return str(appconfig.value("CRAWL_TREE_EXTRACT", "")).strip().lower()


@dataclass
class Block:
    kind: BlockKind
    text: str
    level: int = 0


@dataclass
class ContentTree:
    blocks: list[Block] = field(default_factory=list)

    def add(self, blocks) -> None:
        self.blocks.extend(b for b in blocks if b.text.strip())

    def text(self) -> str:
        return "\n".join(b.text for b in self.blocks)

    def markdown(self) -> str:
        out = []
        for b in self.blocks:
            if b.kind == "h":
                out.append("#" * max(1, b.level or 2) + " " + b.text)
            elif b.kind == "li":
                out.append("- " + b.text)
            elif b.kind == "quote":
                out.append("> " + b.text)
            else:
                out.append(b.text)
        return "\n\n".join(out)


@dataclass
class TreeState:
    done: set[int] = field(default_factory=set)
    min_card_chars: int = 40


def _text(el) -> str:
    return " ".join(el.text_content().split())


def link_density(el) -> float:
    total = len(el.text_content())
    links = sum(len(a.text_content()) for a in el.iter("a"))
    return links / total if total else 1.0


def prune(tree) -> None:
    """Boilerplate removal on the working tree (our own predicates)."""
    for el in list(tree.iter()):
        if not isinstance(el.tag, str) or el.getparent() is None:
            continue
        if el.tag in DROP_TAGS:
            el.drop_tree()
            continue
        # link-dense container with no long paragraph is navigation, not content
        if el.tag in ("div", "ul", "ol", "section"):
            if link_density(el) > 0.5 and not any(len(_text(p)) > 80 for p in el.iter("p")):
                el.drop_tree()


def _table_block(el) -> Block | None:
    rows = []
    for tr in el.iter("tr"):
        cells = [" ".join(c.text_content().split()) for c in tr if isinstance(c.tag, str) and c.tag in ("td", "th")]
        cells = [c for c in cells if c]
        if cells:
            rows.append(" | ".join(cells))
    text = "\n".join(rows)
    return Block("table", text) if text else None


def handle_element(el, state: TreeState) -> list[Block]:
    """One handler dispatch for a single element; returns normalized blocks."""
    tag = el.tag if isinstance(el.tag, str) else ""
    if tag not in BLOCK_TAGS:
        return []
    if tag == "img":
        alt = (el.get("alt") or "").strip()
        return [Block("img", alt)] if alt else []
    if tag == "table":
        b = _table_block(el)
        return [b] if b else []
    text = _text(el)
    if len(text) < MIN_BLOCK_CHARS:
        return []
    level = int(tag[1]) if tag in ("h1", "h2", "h3", "h4", "h5", "h6") else 0
    return [Block(BLOCK_TAGS[tag], text, level)]


def walk(el, state: TreeState) -> list[Block]:
    """Depth-first: handled block tags stop descent, containers descend."""
    if not isinstance(el.tag, str):
        return []
    blocks = handle_element(el, state)
    if blocks:
        return blocks
    out: list[Block] = []
    for child in el:
        out.extend(walk(child, state))
    if not out:
        # leaf container carrying bare text
        text = _text(el)
        if len(text) >= 40:
            out.append(Block("p", text))
    return out


def _card_signature(kid) -> tuple:
    return (kid.tag, tuple(sorted((kid.get("class") or "").split())))


def repeated_items(html: bytes | str, dominance: float = 0.5) -> str:
    """The listing slice: aggregate repeated sibling cards into one tree.

    Structure-gated: the largest group of >=5 same-shape siblings whose cards
    each carry real text. Returns '' when nothing qualifies.
    """
    try:
        tree = lxml.html.fromstring(html.encode("utf-8", "replace") if isinstance(html, str) else html)
    except Exception:  # noqa: BLE001 - a slice failure means "no slice"
        return ""
    prune(tree)
    state = TreeState()
    total = len("\n".join(b.text for b in walk(tree, state)))
    best = ""
    for parent in tree.iter():
        kids = [k for k in parent if isinstance(k.tag, str)]
        if len(kids) < 5:
            continue
        sigs: dict[tuple, list] = {}
        for kid in kids:
            sigs.setdefault(_card_signature(kid), []).append(kid)
        for _, group in sigs.items():
            if len(group) < 5:
                continue
            state = TreeState()
            cards = []
            for card in group:
                # card units keep EVERY token (names, prices, badges): F1
                # counts tokens, and the walk's 20-char floor drops exactly
                # the short lines a product card is made of.
                text = " ".join(card.text_content().split())
                if len(text) >= state.min_card_chars:
                    cards.append(text)
            joined = "\n".join(cards)
            if len(cards) >= 5 and len(joined) > len(best):
                best = joined
    # a listing page is DOMINATED by its repeated structure; a product page
    # with a related-items rail is not, and the rail must not replace the page
    return best if best and len(best) >= dominance * max(1, total) else ""


def aggregate_sections(html: bytes | str) -> str:
    """The service slice: merge content-bearing sections into one tree.

    Structure-gated: needs >= 3 independent prose sections and must dominate
    the page text, so a single-section product page never fires.
    """
    try:
        tree = lxml.html.fromstring(html.encode("utf-8", "replace") if isinstance(html, str) else html)
    except Exception:  # noqa: BLE001 - a slice failure means "no slice"
        return ""
    prune(tree)
    total = len("\n".join(b.text for b in walk(tree, TreeState())))
    parts, seen = [], set()
    for sec in tree.xpath("//section|//article"):
        if link_density(sec) > 0.5:
            continue
        text = "\n".join(b.text for b in walk(sec, TreeState()))
        if len(text) < 120 or text[:120] in seen:
            continue
        seen.add(text[:120])
        parts.append(text)
    merged = "\n".join(parts)
    return merged if len(parts) >= 3 and len(merged) >= 0.5 * max(1, total) else ""
