"""The chrome/trim machinery: what counts as page furniture, and its removal.

Split out of extract.py (the 62KB module debt). Self-contained HTML/DOM
helpers with their own vocabulary, re-exported from crawl.adapters.extract
so existing imports keep working.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import replace
from typing import Any

from lxml import html as lxml_html

from crawl._internal.collapse_c import (
    collapse_ascii,
    collapse_utf8,
    use_c_collapse,
    utf8_available,
)
from crawl.ports import ExtractRecord


def _is_rail(element: Any) -> bool:
    meta = " ".join(
        filter(
            None,
            [
                element.get("class") or "",
                element.get("id") or "",
                element.get("aria-label") or "",
            ],
        )
    ).lower()
    return any(word in meta for word in _RAIL_WORDS)


def _is_pager_list(element: Any) -> bool:
    anchors = []
    for anchor in element.iterdescendants("a"):
        if anchor.get("href") is None:
            continue
        anchors.append(anchor)
        if len(anchors) > 30:
            return False
    if len(anchors) < 3:
        return False
    hrefs = [(anchor.get("href") or "").strip() for anchor in anchors]
    return all(
        href.startswith("#") or bool(_PAGER_HREF.fullmatch(href)) or href in _PAGER_GLYPHS
        for href in hrefs
    )


def _facet_containers(document: Any) -> list[Any]:
    """Nearest non-body/html ancestor holding >=5 checkbox/radio descendants.

    Counts ancestors by walking each control's chain once, then picks each
    control's nearest qualifying ancestor. A per-ancestor XPath per control
    cost 25 ms on an 820-checkbox catalog page.
    """
    controls = document.xpath("//input[@type='checkbox' or @type='radio']")
    if not controls:
        return []
    counts: dict[Any, int] = {}
    for control in controls:
        parent = control.getparent()
        while parent is not None:
            tag = parent.tag
            if not isinstance(tag, str) or tag in ("body", "html"):
                break
            counts[parent] = counts.get(parent, 0) + 1
            parent = parent.getparent()
    found: list[Any] = []
    seen: set[Any] = set()
    for control in controls:
        parent = control.getparent()
        while parent is not None:
            tag = parent.tag
            if not isinstance(tag, str) or tag in ("body", "html"):
                break
            if counts.get(parent, 0) >= 5:
                if parent not in seen:
                    seen.add(parent)
                    found.append(parent)
                break
            parent = parent.getparent()
    return found


def _chrome_elements(document: Any) -> list[Any]:
    """Containers that are chrome by structure: nav, rail, or control-only."""
    candidates = document.xpath("//nav | //footer | //*[@role]")
    parts: list[Any] = [
        element
        for element in candidates
        if element.tag in ("nav", "footer") or element.get("role") in _CHROME_ROLES
    ]
    for element in document.xpath("//ol | //ul"):
        if _is_rail(element) or _is_pager_list(element):
            parts.append(element)
    for form in document.xpath("//form"):
        if not form.xpath(_FORM_CONTROLS_XPATH):
            continue
        text = " ".join(form.text_content().split())
        if len(text) < 400:
            parts.append(form)
    return parts


def _chrome_text(document: Any) -> str:
    try:
        return " ".join(
            " ".join(el.text_content().split()) for el in _chrome_elements(document)
        )
    except Exception:  # noqa: BLE001 - a malformed document is not chrome-dominated
        return ""


def _chrome_ratio(document: Any, text: str, chrome_text: str | None = None) -> float:
    """Fraction of the extraction's tokens that are also chrome tokens."""
    text_tokens = _CHROME_TOKENS.findall(text.lower())
    if not text_tokens:
        return 0.0
    if chrome_text is None:
        chrome_text = _chrome_text(document)
    chrome_tokens = _CHROME_TOKENS.findall(chrome_text.lower())
    if not chrome_tokens:
        return 0.0
    overlap = sum((Counter(chrome_tokens) & Counter(text_tokens)).values())
    return overlap / len(text_tokens)


def _addition_rate(baseline: str, reextract: str) -> float:
    """addition_rate = |new_tokens \\ baseline_tokens| / |baseline_tokens|.

    Token lists come from the WCXB evaluation's tokenizer (lowercase ``\\w+``); the
    difference is over token types, the denominator over baseline token
    occurrences. An empty baseline adds nothing, so the rate is 0.
    """
    base_tokens = _CHROME_TOKENS.findall(baseline.lower())
    if not base_tokens:
        return 0.0
    new_types = set(_CHROME_TOKENS.findall(reextract.lower()))
    return len(new_types - set(base_tokens)) / len(base_tokens)


def _block_link_density(
    words: list[str], spans: dict[int, set[tuple[str, ...]]]
) -> float:
    """Fraction of a block's words covered by whole-anchor token spans.

    A span is an entire <a>'s token tuple, so a word only counts when the
    document groups it with its neighbouring link labels, not when it merely
    appears somewhere in a link.
    """
    if not words:
        return 0.0
    covered = [False] * len(words)
    for start in range(len(words)):
        for length, span_set in spans.items():
            end = start + length
            if end <= len(words) and tuple(words[start:end]) in span_set:
                for pos in range(start, end):
                    covered[pos] = True
    return sum(covered) / len(words)


def _trim_chrome_blocks(document: Any, record: ExtractRecord) -> ExtractRecord:
    """Drop newline blocks that are mostly anchor labels; subtractive only.

    The DOM decides: a block is chrome when at least _TRIM_LINK_DENSITY of
    its words are covered by whole-<a> token spans and it carries at least
    _TRIM_MIN_BLOCK_WORDS words. Nothing is added, so the addition ceiling
    cannot fire on the result.
    """
    text = record.text
    if not text:
        return record
    spans: dict[int, set[tuple[str, ...]]] = {}
    for anchor in document.xpath("//a"):
        words = _CHROME_TOKENS.findall(
            " ".join(anchor.text_content().split()).casefold()
        )
        if 1 <= len(words) <= _TRIM_MAX_ANCHOR_WORDS:
            spans.setdefault(len(words), set()).add(tuple(words))
    if not spans:
        return record
    kept: list[str] = []
    dropped = False
    for line in text.split("\n"):
        words = _CHROME_TOKENS.findall(line.casefold())
        if (
            len(words) >= _TRIM_MIN_BLOCK_WORDS
            and _block_link_density(words, spans) >= _TRIM_LINK_DENSITY
        ):
            dropped = True
            continue
        kept.append(line)
    if not dropped:
        return record
    trimmed = "\n".join(kept)
    # shortcut: a trim removes blocks, not the extraction. An emptied
    # prediction against an empty reference scores a spurious perfect F1.
    if not _CHROME_TOKENS.findall(trimmed.casefold()):
        return record
    return replace(record, text=trimmed)


def _collapse_repeated_regions(text: str) -> str:
    """Drop later runs of sentences that repeat an earlier run verbatim.

    A rendered document states a block once. When extraction re-renders a
    region, the later copy is pipeline output, not structure, so it
    collapses to the first occurrence. Sentences shorter than
    _SHAPE_MIN_SENTENCE_WORDS words ride along with the sentence before
    them, and a lone repeated sentence survives: lists, quotes and
    headings legitimately repeat a line.
    """
    if not text:
        return text
    if use_c_collapse():
        bounds = dict(
            min_sent_words=_SHAPE_MIN_SENTENCE_WORDS,
            min_run_units=_SHAPE_MIN_RUN_UNITS,
            min_run_tokens=_SHAPE_MIN_RUN_TOKENS,
            min_removed_tokens=_SHAPE_MIN_REMOVED_TOKENS,
        )
        if text.isascii():
            return collapse_ascii(text, **bounds)
        if utf8_available():
            return collapse_utf8(text, **bounds)
    parts = _SHAPE_SENTENCE_SPLIT.split(text)
    sentences = parts[0::2]
    n_sentences = len(sentences)
    # Each unit is [first_sentence, last_sentence, key, token_total].
    # The token identity is never read after counting - every consumer
    # sums the Counter - so a running integer replaces it. (The C-rewrite
    # experiment started here: profile said the waste was algorithmic,
    # not interpreter overhead.)
    units: list[list[Any]] = []
    for i, sentence in enumerate(sentences):
        key = " ".join(sentence.split()).casefold()
        tokens = _CHROME_TOKENS.findall(sentence.casefold())
        if len(key.split()) >= _SHAPE_MIN_SENTENCE_WORDS or not units:
            units.append([i, i, key, len(tokens)])
        else:
            unit = units[-1]
            unit[1] = i
            unit[2] = f"{unit[2]} {key}"
            unit[3] += len(tokens)
    index: dict[str, list[int]] = {}
    for pos, unit in enumerate(units):
        index.setdefault(unit[2], []).append(pos)
    keep = [True] * len(units)
    removed = 0
    i = 0
    while i < len(units):
        best = 0
        for j in index.get(units[i][2], ()):
            if j >= i or not keep[j]:
                continue
            length = 0
            while (
                i + length < len(units)
                and j + length < i
                and units[i + length][2] == units[j + length][2]
            ):
                length += 1
            best = max(best, length)
        run_tokens = sum(units[i + t][3] for t in range(best))
        if best >= _SHAPE_MIN_RUN_UNITS and run_tokens >= _SHAPE_MIN_RUN_TOKENS:
            for t in range(best):
                removed += units[i + t][3]
                keep[i + t] = False
            i += best
        else:
            i += 1
    if removed < _SHAPE_MIN_REMOVED_TOKENS:
        return text
    rebuilt: list[str] = []
    for pos, unit in enumerate(units):
        if not keep[pos]:
            continue
        first, last = unit[0], unit[1]
        for s in range(first, last + 1):
            rebuilt.append(sentences[s])
            if s < n_sentences - 1:
                rebuilt.append(parts[2 * s + 1])
    return "".join(rebuilt)


def _strip_catalog_boilerplate(html: str) -> str:
    """Drop region-internal chrome from a page; structure only, no site CSS."""
    try:
        document = lxml_html.fromstring(html)
    except (ValueError, TypeError):
        return html
    try:
        doomed = _chrome_elements(document)
        # Sort and filter selects are UI, never content.
        doomed.extend(document.xpath("//select"))
        # Facet rail: a checkbox container holding the whole facet group.
        doomed.extend(_facet_containers(document))
    except Exception:  # noqa: BLE001 - leave the page whole if chrome is unparsable
        return html
    drop: list[Any] = []
    doomed_set = set(doomed)
    seen_drop: set[Any] = set()
    for node in doomed:
        # An ancestor already on the list drops this node with it.
        if node in seen_drop:
            continue
        if any(ancestor in doomed_set for ancestor in node.iterancestors()):
            continue
        seen_drop.add(node)
        drop.append(node)
    for node in drop:
        try:
            node.drop_tree()
        except Exception:  # noqa: BLE001 - one bad node must not lose the page
            continue
    return str(lxml_html.tostring(document, encoding="unicode", method="html"))


_CATALOG_CHROME_RATIO = 0.18


_CATALOG_LEN_ALPHA = 0.45


_CATALOG_ADDITION_MAX = 0.10


# A baseline at or above this chrome share is junk (the pick IS the page
# furniture), so the addition rate against it is meaningless. Measured on the
# WCXB wrong-block class: junk baselines rate 0.51-0.77 chrome, the one swap
# that must stay rejected sits at 0.34.
_CATALOG_JUNK_BASELINE_CHROME = 0.5


_TRIM_CHROME_RATIO = 0.32


_TRIM_LINK_DENSITY = 0.7


_TRIM_MIN_BLOCK_WORDS = 8


_TRIM_MAX_ANCHOR_WORDS = 10


_SHAPE_MIN_SENTENCE_WORDS = 6


_SHAPE_MIN_RUN_UNITS = 2


_SHAPE_MIN_RUN_TOKENS = 20


_SHAPE_MIN_REMOVED_TOKENS = 20


_SHAPE_SENTENCE_SPLIT = re.compile(r'((?<=[.!?])\s+(?=[A-Z0-9"\'])|\n+)')


_CATALOG_NON_LANE_TYPES = frozenset({"article", "documentation"})


_CHROME_XPATH = (
    "//nav | //footer "
    "| //*[@role='navigation' or @role='contentinfo' or @role='search']"
)


_CHROME_ROLES = frozenset({"navigation", "contentinfo", "search"})


_RAIL_WORDS = ("breadcrumb", "pagination", "pager", "crumb")


_PAGER_HREF = re.compile(r"\d+$")


_PAGER_GLYPHS = frozenset({"prev", "next", "»", "«", "‹", "›"})


_FORM_CONTROLS_XPATH = (
    ".//select | .//input[@type='checkbox' or @type='radio' or @type='search']"
)


_CHROME_TOKENS = re.compile(r"\w+")
