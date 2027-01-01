"""Content-region detector.

Turns flat-text extraction into structured recovery: score DOM nodes by
content density and return the selector that best bounds the primary region.
Excludes chrome by construction, never by keyword lists.

Contract: no I/O, pure lxml, one public function (``detect_main_region``),
one returned CSS selector. The selector is always valid CSS and always
resolves to the element the scorer intended: a bare tag name is ambiguous
(cssselect returns the FIRST match, not the best), so a bare-tag winner
degrades to ``body`` instead of silently scoping to the wrong node.
"""

from __future__ import annotations

import ctypes
import re
from pathlib import Path
from typing import Any

from lxml.html import fromstring as html_fromstring

from crawl.appconfig import env_flag

# Element names that signal a prose container (<main>, <article>, ...).
_CONTAINER_SIGNALS = frozenset({
    "main", "article", "content", "entry", "post", "blog", "news", "story",
    "layout", "section", "remark", "sayer", "discourse-widget",
})

# CSS classes/IDs that mark chrome (nav, footer, cookie, ...).
_CHROME = frozenset({
    "header", "hero", "top", "intro", "brand", "masthead", "menu", "search",
    "cookie", "consent", "banner", "footer", "copyright", "privacy", "terms",
    "contact", "about", "help", "nav", "sitemap", "subscribe", "sidebar",
    "ads", "adsense", "share", "comment", "reply", "widget",
})

# One C-speed scan beats 29 Python `in` scans per element (905 elements
# on a large page): re.search with a literal alternation is exactly
# `any(part in low for part in _CHROME)`.
_CHROME_RE = re.compile("|".join(re.escape(part) for part in sorted(_CHROME)))

# Tags that should never be scored as content (code/scripts/metadata).
_EXCLUDED_TAGS = frozenset(
    {"script", "style", "noscript", "svg", "template", "head", "meta", "link", "base", "title"}
)

_CSS_IDENT = re.compile(r"^-?[A-Za-z_][A-Za-z0-9_-]*$")
_HEADING = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})


def _element_tag(el) -> str:
    """Lowercased tag name, or '' for non-element nodes (comments, decls)."""
    t = getattr(el, "tag", None)
    if not isinstance(t, str):
        try:
            t = el.tag_name or ""
        except AttributeError:
            return ""
    return t.lower().lstrip("!")


def _summarize(s: str) -> tuple[int, bool, bool, bool]:
    """Word summary of *s*: (count, empty, starts-ws, ends-ws)."""
    if not s:
        return (0, True, True, True)
    return (len(s.split()), False, s[0].isspace(), s[-1].isspace())


def _join_summary(a, b):
    """Summary of ``a + b`` from its two halves, in O(1).

    Two strings only interact at their shared boundary: a trailing and a
    leading non-ws character fuse into one word, so subtract one there.
    Associative (not commutative), which is why children fold in document
    order.
    """
    if a[1]:
        return b
    if b[1]:
        return a
    return (a[0] + b[0] - (0 if a[3] or b[2] else 1), False, a[2], b[3])


def _is_chrome(el) -> bool:
    cls = (el.get("class") or "")
    iid = (el.get("id") or "")
    low = f"{cls} {iid}".lower()
    return _CHROME_RE.search(low) is not None


def _css_idents(values: str) -> list[str]:
    """Whitespace-split a class attribute into valid CSS identifiers."""
    return [tok for tok in values.split() if _CSS_IDENT.match(tok)]


def _best_selector(el) -> str:
    """Selector that resolves to exactly this element, or '' when ambiguous."""
    iid = (el.get("id") or "").strip()
    if iid and _CSS_IDENT.match(iid):
        return f"#{iid}"
    classes = _css_idents(el.get("class") or "")[:3]
    if classes:
        return "." + ".".join(classes)
    return ""


def detect_main_region(html: str, document: Any = None) -> str:
    """Return the CSS selector bounding the primary content region.

    Falls back to *body* when nothing beats a trivial default or when the
    winning element has no unambiguous selector (a bare tag would make
    cssselect return its first match, not the best-scoring element)."""
    # C fast path: the summaries walk over the libxml2 tree, the selection
    # loop stays here (exact chrome/exclusion semantics)
    if _C_OK is None:
        _init_c()
    if _C_OK and env_flag("CRAWL_CONTENT_REGION_C", True):
        result = _detect_main_region_c(html, root=document)
        if result is not None:
            return result
    return _detect_main_region_py(html, root=document)


# The C accelerator: content_region_c.so reads the libxml2 tree through
# the node pointer at offset 24 of this lxml build's element object and
# computes the per-element summaries in one walk. The selection loop
# (chrome skip, excluded tags, first-max) stays in Python: its exact
# semantics are three lookups per element against arrays the C returns.
_C_OK = None
_C_LIB = None


class _XMLNode(ctypes.Structure):
    _fields_ = [
        ("_private", ctypes.c_void_p), ("type", ctypes.c_int),
        ("name", ctypes.c_void_p), ("children", ctypes.c_void_p),
        ("last", ctypes.c_void_p), ("parent", ctypes.c_void_p),
        ("next", ctypes.c_void_p), ("prev", ctypes.c_void_p),
        ("doc", ctypes.c_void_p), ("ns", ctypes.c_void_p),
        ("content", ctypes.c_void_p), ("properties", ctypes.c_void_p),
    ]


def _init_c() -> None:
    global _C_OK, _C_LIB, _C_PATTERNS, _C_PATTERN_BUF
    _C_OK = False
    so = Path(__file__).with_name("content_region_c.so")
    if not so.exists() or not env_flag("CRAWL_CONTENT_REGION_C", True):
        return
    try:
        lib = ctypes.CDLL(str(so))
        lib.region_select.restype = ctypes.c_int
        lib.region_select.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_char_p), ctypes.c_int64,
            ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_int32), ctypes.POINTER(ctypes.c_int),
        ]
    except OSError:
        return
    _C_LIB = lib
    # the chrome patterns, passed to C once (kept alive for the CDLL's use)
    parts = sorted(_CHROME)
    _C_PATTERN_BUF = (ctypes.c_char_p * len(parts))(
        *(p.encode() for p in parts)
    )
    _C_PATTERNS = len(parts)
    _C_OK = True


def _c_node_of(el) -> int:
    """The libxml2 node pointer behind an lxml element (offset 24)."""
    return ctypes.c_void_p.from_address(id(el) + 24).value or 0


def _detect_main_region_c(html: str, root: Any = None) -> str | None:
    """C summaries + C selection. None = fall back to the Python path."""
    if root is None:
        root = html_fromstring(html)
    # layout validation: the root's C node must decode to the root's tag
    root_ptr = _c_node_of(root)
    if not root_ptr:
        return None
    node = ctypes.cast(root_ptr, ctypes.POINTER(_XMLNode)).contents
    if node.type != 1 or not node.name or \
            ctypes.cast(node.name, ctypes.c_char_p).value != root.tag.encode():
        return None
    winner = ctypes.c_void_p()
    nonascii = ctypes.c_int()
    path = (ctypes.c_int32 * 256)()
    path_len = ctypes.c_int()
    rc = _C_LIB.region_select(
        ctypes.c_void_p(root_ptr), _C_PATTERN_BUF, _C_PATTERNS,
        ctypes.byref(winner), ctypes.byref(nonascii),
        path, ctypes.byref(path_len),
    )
    if rc != 0:
        return None
    if nonascii.value:
        # a class/id carried non-ASCII bytes: Python's .lower() is the
        # authority, re-run the whole selection there
        return None
    winner_ptr = winner.value or 0
    if winner_ptr == root_ptr:
        return "body"
    # walk the winner's child-index path from the root (lxml element[i]
    # counts every child node type, matching the C's index)
    best = root
    for i in range(path_len.value):
        best = best[path[i]]
    if best is None or _c_node_of(best) != winner_ptr:
        return None
    tag = _element_tag(best) or "body"
    selector = _best_selector(best)
    if not selector:
        if tag in _CONTAINER_SIGNALS and len(root.xpath(f"//{tag}")) == 1:
            return tag
        return "body"
    return selector


def _detect_main_region_py(html: str, root: Any = None) -> str:
    """The original O(n) two-pass scorer (authoritative fallback)."""
    if root is None:
        root = html_fromstring(html)
    best, best_key = root, -1.0

    # One bottom-up pass: each node's word count, heading count and link
    # count come from its own text plus its children in document order.
    # Word counts use a four-scalar summary that merges in O(1), so the
    # pass is O(document) instead of O(sum of subtree sizes). Both counts
    # and the word summary exclude the node itself, matching the old
    # ``.//h1`` / ``.//a`` / ``text_content()`` results; comment text is
    # skipped while comment tails fold up, as itertext does.
    order = list(root.iter())
    tags = {el: _element_tag(el) for el in order}
    kids: dict[object, list] = {}
    for el in order:
        parent = el.getparent()
        if parent is not None:
            # Appending in document order keeps sibling order for the
            # non-commutative word-summary merge. A parent above the
            # iteration root (fragment parses) is collected but never
            # folded, because it is never scored.
            kids.setdefault(parent, []).append(el)

    summaries: dict[object, tuple] = {}
    heads: dict[object, int] = {}
    links: dict[object, int] = {}
    for el in reversed(order):
        cur = _summarize((el.text or "") if tags[el] else "")
        head_n = link_n = 0
        for child in kids.get(el, ()):
            cur = _join_summary(
                cur, _join_summary(summaries[child], _summarize(child.tail or ""))
            )
            head_n += heads[child] + (tags[child] in _HEADING)
            link_n += links[child] + (tags[child] == "a")
        summaries[el] = cur
        heads[el] = head_n
        links[el] = link_n

    # Selection pass: same rule as before, first max in document order wins.
    # Excluded tags (script/style/head/title) score 0, so they cannot win.
    for el in order:
        if _is_chrome(el):
            continue
        tag = tags[el]
        score = 0
        if tag and tag not in _EXCLUDED_TAGS:
            score = summaries[el][0] + heads[el] * 4 - links[el] * 6
        if score > best_key and score > 0:
            best_key = score
            best = el
    if best is root or best_key <= 0:
        return "body"
    tag = _element_tag(best) or "body"
    selector = _best_selector(best)
    if not selector:
        # A bare-tag winner cannot be scoped safely unless the tag is unique
        # in the document (one <main>/<article>); multiple matches would make
        # cssselect return its first match, not the best-scoring element.
        if tag in _CONTAINER_SIGNALS and len(root.xpath(f"//{tag}")) == 1:
            return tag
        return "body"
    return selector
