"""Trafilatura hot-path patches, applied at import with a source guard.

The collapse lesson scaled up: profile inside the hot functions, fix
ALGORITHMIC waste first (byte-identical, no C needed for this class).
The first target is prune_unwanted_nodes' with_backup branch: it calls
tree.text_content() once, then elem.text_content() per matched element,
re-walking overlapping subtrees inside a read-only measurement window
(deletion happens after the check). Memoizing text_content for that
window is provably identical and removes the repeated walks.

Shippable shape: a monkeypatch applied from /crawl's own code (no
site-packages edits - any uv sync would wipe those). The patch only
applies when the upstream source matches the audited shape (prefix
guard), so a trafilatura update can never be silently patched by stale
logic; it falls back to upstream untouched and the gain is lost, not
the fidelity.
"""

import ctypes
import inspect
import logging
import re
import sys

# trafilatura imports lazily (inside apply/revert): importing this module
# must not pay trafilatura's ~260 ms when the surface never extracts
LOGGER = logging.getLogger(__name__)

# The audited upstream shape of prune_unwanted_nodes (trafilatura 2.4.x,
# htmlprocessing.py). If the source drifts, the patch skips itself.
_AUDITED_SHAPE = (
    "def prune_unwanted_nodes(\n"
    "    tree: HtmlElement, nodelist: Sequence[Callable[[HtmlElement], Any]], with_backup: bool = False\n"
    ") -> HtmlElement:\n"
    '    "Prune the HTML tree by removing unwanted sections."\n'
    "    if not with_backup:\n"
)

_patched = False
_upstream = None
_upstream_link_density = None
_patched_link_density_test = None
_ld = None  # the link_density_accel module, bound by apply()


def _text_len(el):
    """len(el.text_content()) via the C codepoint count; the Python
    original on any error (the layout probe is validated per call)."""
    try:
        if _ld is not None and _ld._LIB is not None:
            r = _ld._LIB.text_len_c(ctypes.c_void_p(_ld._c_node_ptr(el)))
            if r >= 0:
                return r
    except Exception:  # noqa: BLE001 - upstream is the authority
        pass
    return len(el.text_content())


def _patched_prune_unwanted_nodes(tree, nodelist, with_backup=False):
    from trafilatura.htmlprocessing import delete_element

    if not with_backup:
        for expression in nodelist:
            for subtree in expression(tree):
                delete_element(subtree)  # the tail text is preserved
        return tree
    # guard: prune nothing if it would remove too much text, the tree keeps its elements
    # the direct loop replaces dict.fromkeys(genexpr): the generator frames
    # measured 49.7 ms own per 10 crawls (the war-room discover rank 3)
    matches = {}
    for expression in nodelist:
        for elem in expression(tree):
            matches[elem] = None
    outer = [elem for elem in matches if not any(a in matches for a in elem.iterancestors())]
    # read-only window: the guard's two text_content() walks become C
    # codepoint counts (len() needs the count, not the string)
    old_len = _text_len(tree)
    # todo: adjust for recall and precision settings
    if old_len - sum(_text_len(elem) for elem in outer) > old_len / 7:
        for elem in outer:
            delete_element(elem)
    return tree


# ---------------------------------------------------------------------------
# the OVERALL_DISCARD Python port (upstream f3beff8e, PR #1237)
#
# 2.4.0 predates the upstream commit (merged 2026-12-15): its two
# OVERALL_DISCARD_XPATH expressions run a re:test() Python callback per
# element (measured 20.62 ms / 8 crawls, 22,019 re.Pattern.search calls).
# f3beff8e replaced them with attribute checks in Python; the functions
# below port it verbatim, sourcing the token vocabulary from the installed
# xpaths module so a token drift fails the shape check instead of silently
# changing the discard rules. Upstream's own differential: the same
# elements selected on all 117 test pages, ~10% on ~1 MB pages.
# ---------------------------------------------------------------------------
_DISCARD_TAGS = ("div", "item", "list", "p", "section", "span")
_discard_re: dict | None = None  # populated once by _install_discard_port
_upstream_overall_discard: list | None = None


def _first_of(elem, first: str, first_value: str | None, second: str, second_value: str | None) -> str | None:
    """The value XPath gives to @first|@second: whichever attribute comes first in the source."""
    if first_value is None or second_value is None:
        return first_value if second_value is None else second_value
    names = elem.keys()
    return first_value if names.index(first) < names.index(second) else second_value


def _discard_boilerplate(tree):
    """Navigation, ads, share bars, footers (the first OVERALL_DISCARD expression)."""
    found = []
    class_verdicts: dict[str, bool] = {}
    cookie_re, id_re, class_re = _discard_re["cookie"], _discard_re["id"], _discard_re["class"]
    for elem in tree.iterdescendants(_DISCARD_TAGS):
        elem_id, elem_class = elem.get("id"), elem.get("class")
        if elem_class is not None:
            verdict = class_verdicts.get(elem_class)
            if verdict is None:
                verdict = class_verdicts[elem_class] = bool(class_re.search(elem_class))
            if verdict:
                found.append(elem)
                continue
        if elem_id is not None and id_re.search(elem_id):
            found.append(elem)
            continue
        role = elem.get("role")
        component = elem.get("data-component")
        if (
            elem.get("data-lp-replacement-content") is not None
            or (role is not None and "nav" in role.replace("N", "n"))
            or (component is not None and "MostPopularStories" in component)
            or (
                (elem_id is not None or elem_class is not None)
                and cookie_re.search(_first_of(elem, "id", elem_id, "class", elem_class) or "")
            )
        ):
            found.append(elem)
    return found


def _discard_hidden(tree):
    """Hidden elements and comment leftovers (the second OVERALL_DISCARD expression)."""
    found = []
    class_verdicts: dict[str, bool] = {}
    hidden_class_re = _discard_re["hidden_class"]
    for elem in tree.iterdescendants("*"):
        elem_class = elem.get("class")
        if elem_class is not None:
            verdict = class_verdicts.get(elem_class)
            if verdict is None:
                verdict = class_verdicts[elem_class] = bool(hidden_class_re.search(elem_class))
            if verdict:
                found.append(elem)
                continue
        elem_id, style = elem.get("id"), elem.get("style")
        if (
            (_first_of(elem, "id", elem_id, "class", elem_class) or "").startswith("reply-")
            or "hidden" in (_first_of(elem, "id", elem_id, "style", style) or "")
            or (style is not None and ("display:none" in style or "display: none" in style))
            or (elem_id is not None and ("reader-comments" in elem_id or "akismet" in elem_id))
            or elem.get("aria-hidden") == "true"
        ):
            found.append(elem)
    return found


def _install_discard_port() -> bool:
    """Swap the two OVERALL_DISCARD XPath expressions for the Python port."""
    global _upstream_overall_discard, _discard_re
    import trafilatura.xpaths as xpaths_mod

    needed = (
        "_CONSENT_ID_CLASS_TOKENS",
        "_OVERALL_DISCARD_BOTH_TOKENS",
        "_OVERALL_DISCARD_ID_TOKENS",
        "_OVERALL_DISCARD_CLASS_TOKENS",
        "_alt",
    )
    if not all(hasattr(xpaths_mod, name) for name in needed):
        return False
    old = xpaths_mod.OVERALL_DISCARD_XPATH
    from lxml.etree import XPath  # noqa: PLC0415 - install-time only

    if not (isinstance(old, list) and len(old) == 2 and all(isinstance(x, XPath) for x in old)):
        return False
    from trafilatura.xpaths import (  # noqa: PLC0415 - install-time only
        _CONSENT_ID_CLASS_TOKENS,
        _OVERALL_DISCARD_BOTH_TOKENS,
        _OVERALL_DISCARD_CLASS_TOKENS,
        _OVERALL_DISCARD_ID_TOKENS,
        _alt,
    )

    _discard_re = {
        "cookie": re.compile(_alt(_CONSENT_ID_CLASS_TOKENS)),
        "id": re.compile(_alt(_OVERALL_DISCARD_BOTH_TOKENS + _OVERALL_DISCARD_ID_TOKENS)),
        "class": re.compile(_alt(_OVERALL_DISCARD_BOTH_TOKENS + _OVERALL_DISCARD_CLASS_TOKENS)),
        "hidden_class": re.compile(
            "^hide-|comments-title|nocomments|-reply-|message|akismet|suggest-links"
            "|-hide-|hide-print| hidden| hide|noprint|notloaded"
        ),
    }
    _upstream_overall_discard = old
    replacement = [_discard_boilerplate, _discard_hidden]
    xpaths_mod.OVERALL_DISCARD_XPATH = replacement
    # the importers bind the name at import time; rebind there too
    for modname in ("trafilatura.main_extractor", "trafilatura.external"):
        mod = sys.modules.get(modname)
        if mod is not None and hasattr(mod, "OVERALL_DISCARD_XPATH"):
            mod.OVERALL_DISCARD_XPATH = replacement
    return True


# ---------------------------------------------------------------------------
# the tree_cleaning undo guard (upstream #1232, merged 2026-12-15)
#
# 2.4.0's tree_cleaning can undo its own deletions when cleaning swallows
# every paragraph (<50 words / recall focus), and the undo restores
# scripts and styles: measured on the installed 2.4.0, a swallowed-shop
# page leaks window.checkout JSON (276 chars) into the output, with and
# without the other patches. #1232 strips the non-content elements
# (head/noscript/script/style) BEFORE the undo snapshot so an undo can
# never restore them. The guard is inserted verbatim; the rest of the
# function is the 2.4.0 original, and the source guard below fails the
# install on any drift (the gain is lost, not the fidelity).
# ---------------------------------------------------------------------------
_AUDITED_CLEANING_SNIPPET = (
    "    # strip targeted elements\n"
    "    strip_tags(tree, *stripping_list)\n"
    "\n"
    "    # undo the deletions if they remove every paragraph"
)

_UPSTREAM_TREE_CLEANING = None


def _install_cleaning_guard() -> bool:
    """Swap tree_cleaning for the #1232-guarded version on an exact-shape match.

    The patched function is the VERBATIM upstream source with the guard
    lines inserted mechanically - nothing is hand-copied, so the patch
    cannot drift from what the installed trafilatura actually runs. Any
    source drift fails the snippet check and the install is skipped.
    """
    global _UPSTREAM_TREE_CLEANING
    import trafilatura.htmlprocessing as hp

    fn = hp.tree_cleaning
    try:
        source = inspect.getsource(fn)
    except (OSError, TypeError):
        return False
    if _AUDITED_CLEANING_SNIPPET not in source or "ALWAYS_CLEANED" in source:
        return False
    guard = (
        "\n"
        "    # #1232: remove non-prose elements before the undo snapshot so an undo cannot restore scripts/styles\n"
        "    if non_content := cleaning_list & {\"head\", \"noscript\", \"script\", \"style\"}:\n"
        "        strip_elements(tree, *non_content, with_tail=False)\n"
        "        cleaning_list -= non_content\n"
        "\n"
        "    # undo the deletions"
    )
    guarded = source.replace(
        "    # undo the deletions if they remove every paragraph",
        guard.lstrip("\n"),
        1,
    )
    if guarded == source or "non_content" not in guarded:
        return False
    namespace = dict(fn.__globals__)
    exec(compile(guarded, fn.__code__.co_filename, "exec"), namespace)  # noqa: S102 - the audited upstream source, verified by the snippet guard
    patched = namespace["tree_cleaning"]
    _UPSTREAM_TREE_CLEANING = fn
    hp.tree_cleaning = patched
    for modname in ("trafilatura.core", "trafilatura.main_extractor", "trafilatura.external"):
        mod = sys.modules.get(modname)
        if mod is not None and getattr(mod, "tree_cleaning", None) is fn:
            mod.tree_cleaning = patched
    return True


def apply() -> bool:
    """Install the patch. Returns True when installed, False when the
    upstream source shape does not match (or it is already installed)."""
    global _patched
    if _patched:
        return True
    # the link-density C port: the predicate is read-only and the
    # differential proved decision-identity (24 trees + 3244 multilingual
    # elements); any error falls back to upstream per call
    import trafilatura.htmlprocessing
    import trafilatura.main_extractor

    from crawl._internal import link_density_accel

    global _ld
    _ld = link_density_accel
    link_density_accel._init()
    if link_density_accel.available():
        global _patched_link_density_test
        def _patched_link_density_test(element, favor_precision=False):
            try:
                return link_density_accel.link_density_c(element, favor_precision)
            except Exception:  # noqa: BLE001 - upstream is the authority
                return _upstream_link_density(element, favor_precision)

        global _upstream_link_density
        _upstream_link_density = trafilatura.htmlprocessing.link_density_test
        trafilatura.htmlprocessing.link_density_test = _patched_link_density_test
        if hasattr(trafilatura.main_extractor, "link_density_test"):
            trafilatura.main_extractor.link_density_test = _patched_link_density_test
    fn = trafilatura.htmlprocessing.prune_unwanted_nodes
    try:
        source = inspect.getsource(fn)
    except (OSError, TypeError):
        return False
    if not source.startswith(_AUDITED_SHAPE):
        LOGGER.info("trafilatura prune_unwanted_nodes drifted; patch skipped")
        return False
    global _upstream
    _upstream = fn
    trafilatura.htmlprocessing.prune_unwanted_nodes = _patched_prune_unwanted_nodes
    # main_extractor binds the name at import time; rebind there too
    main_extractor = sys.modules.get("trafilatura.main_extractor")
    if main_extractor is not None and hasattr(main_extractor, "prune_unwanted_nodes"):
        main_extractor.prune_unwanted_nodes = _patched_prune_unwanted_nodes
    # the OVERALL_DISCARD Python port (upstream f3beff8e): skip silently on
    # drift - the XPaths stay upstream and the gain is lost, not the fidelity
    _discard_ok = _install_discard_port()
    if not _discard_ok:
        LOGGER.info("trafilatura OVERALL_DISCARD shape drifted; discard port skipped")
    # the tree_cleaning undo guard (upstream #1232): the same contract
    if not _install_cleaning_guard():
        LOGGER.info("trafilatura tree_cleaning shape drifted; #1232 guard skipped")
    _patched = True
    return True


def revert() -> None:
    """Restore the upstream functions (differential tests use this)."""
    global _patched
    import trafilatura.htmlprocessing

    if _upstream is not None:
        trafilatura.htmlprocessing.prune_unwanted_nodes = _upstream
        main_extractor = sys.modules.get("trafilatura.main_extractor")
        if main_extractor is not None and hasattr(main_extractor, "prune_unwanted_nodes"):
            main_extractor.prune_unwanted_nodes = _upstream
    if _upstream_link_density is not None:
        trafilatura.htmlprocessing.link_density_test = _upstream_link_density
        main_extractor = sys.modules.get("trafilatura.main_extractor")
        if main_extractor is not None and hasattr(main_extractor, "link_density_test"):
            main_extractor.link_density_test = _upstream_link_density
    if _upstream_overall_discard is not None:
        import trafilatura.xpaths as xpaths_mod

        xpaths_mod.OVERALL_DISCARD_XPATH = _upstream_overall_discard
        for modname in ("trafilatura.main_extractor", "trafilatura.external"):
            mod = sys.modules.get(modname)
            if mod is not None and hasattr(mod, "OVERALL_DISCARD_XPATH"):
                mod.OVERALL_DISCARD_XPATH = _upstream_overall_discard
    if _UPSTREAM_TREE_CLEANING is not None:
        import trafilatura.htmlprocessing as hp

        hp.tree_cleaning = _UPSTREAM_TREE_CLEANING
        for modname in ("trafilatura.core", "trafilatura.main_extractor", "trafilatura.external"):
            mod = sys.modules.get(modname)
            if mod is not None and getattr(mod, "tree_cleaning", None) is not None and getattr(mod, "tree_cleaning") is not _UPSTREAM_TREE_CLEANING:
                mod.tree_cleaning = _UPSTREAM_TREE_CLEANING
    _patched = False
