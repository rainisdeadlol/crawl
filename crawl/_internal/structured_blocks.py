"""Structured blocks: turn a DOM subtree into semantic blocks.

Turns flat-text extraction into structured recovery: classify each element
of a scoped DOM subtree into a block kind (heading, paragraph, list, table,
quote, code, list item) instead of dumping the whole visible text.

Contract: pure lxml, no I/O. One entry point: structured_blocks(document,
region_selector) -> list[dict].
"""

from __future__ import annotations

import re
from types import MappingProxyType
from urllib.parse import unquote, urlsplit

from lxml import html as lxml_html

from crawl.appconfig import env_flag

# Elements whose subtree text never reaches a block's string value: the
# no-copy floor relies on this to reproduce drop_tree("//script|//style")
# semantics (drop_tree removes the subtree text; tails merge backward, which
# the raw-text walk reproduces by skipping the element and keeping the tail).
_NON_TEXT_TAGS = frozenset({"script", "style"})

# Leaf block tags -> kind name.
_LEAF = MappingProxyType({
    "p": "paragraph",
    "h1": "heading", "h2": "heading", "h3": "heading",
    "h4": "heading", "h5": "heading", "h6": "heading",
    "li": "list_item",
    "td": "table_cell", "th": "table_cell",
    "blockquote": "quote",
    "pre": "code",
    "figcaption": "caption",
})

# Wrapper tags that group leaf blocks.
_WRAPPER = MappingProxyType({
    "ul": "list", "ol": "list", "table": "table", "dl": "definition_list",
})

# Prose outside site chrome: nav/header/footer/aside carry scaffolding, so a
# main-content extraction is judged against this, not the whole body. The
# chrome set matches content_region's chrome (aside is a supporting surface).
_PROSE_TAGS = frozenset({
    "p", "li", "blockquote", "pre", "td", "th", "dd", "dt", "figcaption",
    "h1", "h2", "h3", "h4", "h5", "h6",
})
_PROSE_EXCLUDED_ANCESTORS = frozenset({"nav", "header", "footer", "aside"})

# Recovery floor for supplementary surfaces: deep-body windows and the
# sparse-shell route replace exist to recover prose the primary extraction
# dropped. Once the extraction carries the page's prose, re-joining the same
# DOM ships a second copy, so supplements run a tight budget; a stub keeps
# the full budget. On the 677-page over-ship slice, deepbody at 1000 added
# chars is +0.0322 / +0.0096 macro F1, and pages below this floor are where
# the supplements carry the content, so cutting them costs ~17% of that
# gain and leaves 2/6 and 2/10 regressions.
_RECOVERY_COVERAGE = 0.5
# Below this many chars the primary cannot carry a page's prose: a stub.
_RECOVERY_STUB_CHARS = 1_024
# Prose elements shorter than this are chrome fragments, not coverage probes.
# Headers ARE coverage probes: deep-body windows recover h2-anchored bodies,
# and headers are short (the thin-recovery fixture's anchor is 21 chars), so
# the floor must sit below header length or the gate never sees them.
_RECOVERY_PROSE_MIN_CHARS = 12
# Substring checks are capped at this many sampled prose elements.
_RECOVERY_SAMPLE_MAX = 64


def _raw_text(el, memo, depth=0) -> str:
    """Raw XPath string() value of el, computed once per pass (memoized).

    Byte-identical to el.text_content() (etree XPath string()): el.text,
    then for each child in document order the child's string value followed
    by the child's tail. Comments and processing instructions contribute no
    string value - only their tails are text. Falls back to the C call past
    a depth guard so pathological nesting cannot hit the recursion limit.
    """
    got = memo.get(el)
    if got is not None:
        return got
    if depth >= 300:
        raw = el.text_content() or ""
        memo[el] = raw
        return raw
    parts = []
    text = el.text
    if text:
        parts.append(text)
    for child in el:
        if isinstance(child.tag, str) and child.tag not in _NON_TEXT_TAGS:
            parts.append(_raw_text(child, memo, depth + 1))
        tail = child.tail
        if tail:
            parts.append(tail)
    raw = "".join(parts)
    memo[el] = raw
    return raw


def _block_text(el, memo=None) -> str:
    if len(el) == 0:
        return " ".join(el.text.split()) if el.text else ""
    if memo is None:
        return " ".join((el.text_content() or "").split())
    return " ".join(_raw_text(el, memo).split())


def _own_text(el) -> str:
    """Text nodes the element itself owns (not inside any child element).

    Each text node belongs to exactly one element this way, so own-text
    blocks never duplicate a descendant block's content.
    """
    if len(el) == 0:
        return " ".join(el.text.split()) if el.text else ""
    parts: list[str] = []
    if el.text:
        parts.append(el.text)
    for child in el:
        if child.tail:
            parts.append(child.tail)
    if not parts:
        return ""
    return " ".join(" ".join(parts).split())


def _selector(el) -> str:
    iid = el.get("id") or ""
    cls = el.get("class") or ""
    tag = (el.tag or "body").lower()
    if iid:
        return f"#{iid}"
    if cls:
        return f".{cls.replace(' ', '.')}"
    return tag


def _table_rows(el) -> list[list[str]]:
    rows: list[list[str]] = []
    for tr in el.xpath(".//tr"):
        cells = [(" ".join(c.text_content().split())) for c in tr.xpath("./th|./td")]
        if cells:
            rows.append(cells)
    return rows


def _list_items(el, memo=None) -> list[str]:
    return [_block_text(li, memo) for li in el.xpath(".//li")]


def _make_block(el, memo=None) -> dict[str, object]:
    # lxml.html .iter() yields nodes; non-element nodes (comments, decls)
    # expose .tag as a method, not a string. Skip anything not a real element
    # before touching .tag/.tag_name.
    t = getattr(el, "tag", None)
    if not isinstance(t, str):
        try:
            t = el.tag_name or ""
        except AttributeError:
            return None
    tag = t.lower().lstrip("!")
    if tag in _NON_TEXT_TAGS:
        return None
    if tag == "table":
        return {"kind": "table", "text": _block_text(el, memo), "selector": _selector(el), "rows": _table_rows(el)}
    if tag in ("ul", "ol"):
        return {"kind": "list", "text": _block_text(el, memo), "selector": _selector(el), "items": _list_items(el, memo)}
    if tag.startswith("h") and len(tag) >= 2 and tag[1:].isdigit():
        return {"kind": "heading", "level": int(tag[1]), "text": _block_text(el, memo), "selector": _selector(el)}
    if tag in _LEAF:
        return {"kind": _LEAF[tag], "text": _block_text(el, memo), "selector": _selector(el)}
    # Container with direct text of its own (comment spans, cells, lead-ins):
    # the text nodes it owns are content no descendant block captures. Each
    # text node belongs to exactly one element, so this cannot duplicate.
    own = _own_text(el)
    if len(own.split()) >= 3 or len(own) >= 40:
        return {"kind": "text", "text": own, "selector": _selector(el)}
    return None


def _region_roots(document: lxml_html.HtmlElement, selector: str) -> list[lxml_html.HtmlElement]:
    """Elements a region selector bounds, loss-aware.

    A selector may match MANY elements (a repeated component class such as
    ``.commtext.c00`` marks every comment). The region is then the union of
    all matches: scoping to the first silently dropped every sibling. Nested
    matches are skipped (already covered by their ancestor's subtree). An
    unmatched or invalid selector falls back to the whole document.
    """
    if selector == "body":
        return [document]
    try:
        hits = document.cssselect(selector)
    except Exception:  # noqa: BLE001 - invalid selector: keep the whole page
        hits = []
    if not hits:
        return [document]
    roots: list[lxml_html.HtmlElement] = []
    for hit in hits:
        if any(_is_same_or_inside(hit, root) for root in roots):
            continue
        roots.append(hit)
    return roots


def _is_same_or_inside(node: lxml_html.HtmlElement, root: lxml_html.HtmlElement) -> bool:
    return node is root or any(a is root for a in node.iterancestors())


def structured_blocks(
    document: lxml_html.HtmlElement,
    selector: str,
    *,
    roots: list[lxml_html.HtmlElement] | None = None,
) -> list[dict[str, object]]:
    """Extract structured blocks scoped to the CSS selector.

    If the selector does not match anything, or is not valid CSS, returns
    blocks from the document root (loss-aware fallback: scoping must never
    lose the page's content). A selector matching many elements scopes to
    their union, in document order.
    """
    blocks: list[dict[str, object]] = []
    if roots is None:
        roots = _region_roots(document, selector)
    memo: dict | None = {} if env_flag("CRAWL_BLOCKS_MEMO", True) else None
    for root in roots:
        for el in root.iter():
            block = _make_block(el, memo)
            if block is not None:
                blocks.append(block)
    return blocks


def _is_hidden(element) -> bool:
    if element.get("hidden") is not None:
        return True
    style = element.get("style")
    return bool(style) and (
        "display:none" in style or "display: none" in style
    )


def _prose_texts(document: lxml_html.HtmlElement) -> list[str]:
    """Normalized text of the prose elements a primary must carry.

    Chrome (nav/header/footer/aside), hidden nodes and prose nested inside
    prose are excluded: a list item inside a counted paragraph is the same
    content twice, and scaffolding is not coverage.

    One pruned DFS: an excluded ancestor or a selected prose element stops
    the descent, so only the tree outside prose and chrome is visited. This
    replaces the ancestor-heavy XPath, measured 3.3-3.7x faster
    (625.7 -> 191.8 ms on 200 WCXB pages, 0 output differences).
    """
    root_tag = getattr(document, "tag", None)
    if (
        not isinstance(root_tag, str)
        or root_tag in _PROSE_EXCLUDED_ANCESTORS
        or root_tag in _PROSE_TAGS
        or _is_hidden(document)
    ):
        return []
    texts: list[str] = []
    stack: list[lxml_html.HtmlElement] = []
    for child in reversed(document):
        if isinstance(child.tag, str):
            stack.append(child)
    while stack:
        element = stack.pop()
        tag = element.tag
        if tag in _PROSE_EXCLUDED_ANCESTORS or _is_hidden(element):
            continue
        if tag in _PROSE_TAGS:
            text = " ".join((element.text_content() or "").split())
            if len(text) >= _RECOVERY_PROSE_MIN_CHARS:
                texts.append(text)
            continue
        for child in reversed(element):
            if isinstance(child.tag, str):
                stack.append(child)
    return texts


def prose_coverage(
    document: lxml_html.HtmlElement,
    primary_text: str,
    prose_texts: list[str] | None = None,
) -> float:
    """Fraction of the page's prose elements the primary already carries.

    0.0 when the DOM holds no counted prose, so a chrome-only page can never
    read as covering. Subsampled to ``_RECOVERY_SAMPLE_MAX`` so one long
    listing cannot swamp the signal with near-duplicate items.
    """
    texts = _prose_texts(document) if prose_texts is None else prose_texts
    if not texts:
        return 0.0
    if len(texts) > _RECOVERY_SAMPLE_MAX:
        step = len(texts) / _RECOVERY_SAMPLE_MAX
        texts = [texts[int(i * step)] for i in range(_RECOVERY_SAMPLE_MAX)]
    return sum(1 for text in texts if text in primary_text) / len(texts)


# Region-length ratio below which the primary cannot be covering. The
# ratio alone is a broken discriminator (11k of nav soup against a 2k
# body carries none of the body), so covering_extraction ANDs it with
# prose coverage. The full-dev sweep is flat from 0.2 to 0.3 and drops
# at 0.1 (gate_cov11.log); 0.2 is the looser floor.
_COVERING_REGION_RATIO = 0.2


def covering_extraction(
    document: lxml_html.HtmlElement,
    primary_text: str,
    region_text: str,
    prose_texts: list[str] | None = None,
) -> bool:
    """Whether the primary is a covering extraction, not a recovery case.

    Covering means the primary is a real extraction (past the stub floor),
    is at least ``_COVERING_REGION_RATIO`` of the region by length, and
    carries at least one prose element of it. The last condition is what
    keeps the length ratio honest: a nav dump can dwarf the body and carry
    none of it, and it must stay recoverable.
    """
    if len(primary_text) < _RECOVERY_STUB_CHARS:
        return False
    if len(primary_text) < _COVERING_REGION_RATIO * len(region_text):
        return False
    return prose_coverage(document, primary_text, prose_texts) > 0


def recovery_mode(
    document: lxml_html.HtmlElement,
    primary_text: str,
    prose_texts: list[str] | None = None,
) -> bool:
    """Whether supplementary surfaces must keep their full recovery budget.

    Supplements (deep-body windows, route data, supporting labels) exist to
    recover prose the primary extraction dropped. Judged by ELEMENT COVERAGE,
    not length: the fraction of the page's prose elements whose text the
    primary already carries. Length was a broken discriminator - trafilatura
    can ship 11k chars of nav soup against 2k of body prose and still carry
    none of the body (the template-anchor fixture), and the over-ship class
    is exactly the pages where the primary does carry the prose. A page with
    no counted prose elements, or a stub primary that cannot possibly carry
    them, recovers at full budget. DOM-only and language-agnostic: the
    over-ship class spans both languages, so the gate is keyed to neither.
    """
    if len(primary_text) < _RECOVERY_STUB_CHARS:
        return True
    return prose_coverage(document, primary_text, prose_texts) < _RECOVERY_COVERAGE


def _slug_label(href: str) -> str:
    """Destination-slug label for a label-less link (image-map ``area``).

    An ``<area>`` carries no text; screen readers announce its href. The
    slug is the page author's own name for the destination, so reading it as
    the label is provenance-preserving, not invention.
    """
    stem = unquote(urlsplit(href).path.rsplit("/", 1)[-1])
    if "." in stem:
        stem = stem.rsplit(".", 1)[0]
    name = " ".join(re.sub(r"[-_]+", " ", stem).split())[:60]
    if len(name) < 3 or not re.search(r"[A-Za-z]", name):
        return ""
    return name


def _container_labels(el, limit: int = 40) -> list[str]:
    """Anchor labels of a link-dense container, deduped, order-preserved.

    Labels are collected per TEXT NODE, not per anchor: stacked card labels
    (``<span>Crawl</span><span>Content extracted...</span>``) would otherwise
    concatenate into one word ('CrawlContent') and stop matching anything.
    Image-map ``area`` elements have no text, so their destination slug
    becomes the label (the screen-reader rule).
    """
    out: list[str] = []
    seen: set[str] = set()

    def _keep(text: str) -> bool:
        if text:
            key = text.casefold()
            if key not in seen:
                seen.add(key)
                out.append(text)
                return len(out) >= limit
        return False

    for a in el.xpath(".//a"):
        for node in a.xpath(".//text()"):
            text = " ".join(str(node).split())
            if _keep(text):
                return out
    for area in el.xpath(".//area[@href]"):
        if _keep(_slug_label(area.get("href") or "")):
            return out
    return out


def supporting_blocks(
    document: lxml_html.HtmlElement, primary_selector: str,
    *, max_containers: int = 8, max_total_text: int = 200,
    roots: list[lxml_html.HtmlElement] | None = None,
) -> list[dict[str, object]]:
    """Content-bearing containers OUTSIDE the primary region.

    Loss-aware second surface: docs menus, sidebars and footer resources are
    useful information even though they are not the article. Emits
    ``navigation`` blocks (anchor labels with provenance) for link-dense
    containers, skipping hard chrome (cookie banners, ads, modals) and
    anything inside the primary region. Bounded by max_containers and
    max_total_text so a link farm cannot flood the output. The budget is a
    supplement, not a second copy of the page: the budget sweep measured
    2000 -> 500 chars at +0.0114 macro F1, product/collection/listing all up;
    500 -> 200 added +0.0043 marginal F1 inside the four-cut combo, with the
    navigation provenance label unchanged.
    """
    primaries = (
        _region_roots(document, primary_selector) if roots is None else list(roots)
    )
    if primaries == [document]:
        primaries = []  # whole-document primary: nothing to exclude
    blocks: list[dict[str, object]] = []
    used_chars = 0
    n_containers = 0
    emitted: list[lxml_html.HtmlElement] = []

    for el in document.xpath("//nav | //aside | //footer | //ul | //ol | //dl | //map"):
        if n_containers >= max_containers or used_chars >= max_total_text:
            break
        if any(_is_same_or_inside(el, prim) for prim in primaries):
            continue
        if any(_is_same_or_inside(el, e) for e in emitted):
            continue  # nested inside a container already emitted
        cls = f"{el.get('class') or ''} {el.get('id') or ''}".lower()
        if any(part in cls for part in ("cookie", "consent", "ads", "adsense", "modal", "overlay", "banner")):
            continue
        items = _container_labels(el)
        if len(items) < 3:
            continue
        text = " ".join(items)
        if used_chars + len(text) > max_total_text:
            break
        emitted.append(el)
        used_chars += len(text)
        n_containers += 1
        blocks.append(
            {"kind": "navigation", "text": text, "selector": _selector(el),
             "items": items, "source": "supporting"}
        )
    return blocks


def blocks_text(blocks: list[dict[str, object]]) -> str:
    """Concatenate block text in tree order -> plain text scope."""
    return " ".join(str(b.get("text", "")) for b in blocks if b.get("text"))


def blocks_markdown(blocks: list[dict[str, object]]) -> str:
    """Render blocks as markdown text."""
    lines: list[str] = []
    for b in blocks:
        kind = b.get("kind", "")
        text = b.get("text", "")
        if kind == "heading":
            lines.append(f"{'#' * int(b.get('level', 1))} {text}")
        elif kind == "paragraph":
            lines.append(text)
        elif kind == "list":
            items = b.get("items")
            if isinstance(items, list):
                lines.extend(f"- {it}" for it in items)
            else:
                lines.append(text)
        elif kind == "table":
            rows = b.get("rows")
            if isinstance(rows, list) and rows:
                # Ragged tables are the norm on real pages: a row may carry
                # fewer or more cells than rows[0]. Pad every row to the
                # widest and size columns over all rows.
                n_cols = max(len(row) for row in rows)
                widths = [
                    max(len(row[i]) if i < len(row) else 0 for row in rows)
                    for i in range(n_cols)
                ]
                for pos, row in enumerate(rows):
                    cells = [row[i] if i < len(row) else "" for i in range(n_cols)]
                    lines.append(" | ".join(cell.ljust(widths[i]) for i, cell in enumerate(cells)))
                    if pos == 0:
                        lines.append(" | ".join("-" * w for w in widths))
            else:
                lines.append(text)
        elif kind == "quote":
            lines.append(f"> {text}")
        elif kind == "code":
            lines.append(f"`{text}`")
        else:
            lines.append(text)
    return "\n".join(lines)
