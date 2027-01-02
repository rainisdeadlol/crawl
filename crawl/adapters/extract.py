"""Extraction behind ExtractPort: trafilatura primary, lxml floor."""
from __future__ import annotations

import copy
import gc
import json
import re
from collections import Counter
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from types import MappingProxyType
from typing import Any

from lxml import html as lxml_html

from crawl._internal import (
    content_region,
    datamine,
    deepbody,
    structured,
    trafilatura_patches,
)
from crawl._internal.classifier import classify
from crawl._internal.content_tree import aggregate_sections, repeated_items, tree_mode
from crawl._internal.merge import merge_records
from crawl._internal.structured_blocks import (
    _RECOVERY_COVERAGE,
    _prose_texts,
    _region_roots,
    blocks_markdown,
    blocks_text,
    covering_extraction,
    prose_coverage,
    recovery_mode,
    structured_blocks,
    supporting_blocks,
)
from crawl.adapters.extract_chrome import (  # noqa: F401 - re-exported for the existing importers
    _CATALOG_ADDITION_MAX,
    _CATALOG_CHROME_RATIO,
    _CATALOG_JUNK_BASELINE_CHROME,
    _CATALOG_LEN_ALPHA,
    _CATALOG_NON_LANE_TYPES,
    _CHROME_TOKENS,
    _CHROME_XPATH,
    _FORM_CONTROLS_XPATH,
    _PAGER_GLYPHS,
    _PAGER_HREF,
    _RAIL_WORDS,
    _SHAPE_MIN_REMOVED_TOKENS,
    _SHAPE_MIN_RUN_TOKENS,
    _SHAPE_MIN_RUN_UNITS,
    _SHAPE_MIN_SENTENCE_WORDS,
    _SHAPE_SENTENCE_SPLIT,
    _TRIM_CHROME_RATIO,
    _TRIM_LINK_DENSITY,
    _TRIM_MAX_ANCHOR_WORDS,
    _TRIM_MIN_BLOCK_WORDS,
    _addition_rate,
    _block_link_density,
    _chrome_elements,
    _chrome_ratio,
    _chrome_text,
    _collapse_repeated_regions,
    _is_pager_list,
    _is_rail,
    _strip_catalog_boilerplate,
    _trim_chrome_blocks,
)
from crawl.adapters.extract_markers import (  # noqa: F401 - re-exported for the existing importers
    _PARKED_MARKERS,
    _SOFT404_MARKERS,
    _dead_site_marker,
    _degraded_reason,
)
from crawl.adapters.extract_surface import (  # noqa: F401 - re-exported for the existing importers
    _CITATION_LIMIT,
    _HASH_NAME_RE,
    _IFRAME_LIMIT,
    _IMAGE_ALT_MAX,
    _IMAGE_LIMIT,
    _IMAGE_META_ALT_LIMIT,
    _IMAGE_META_LIMIT,
    _IMAGE_NAME_MAX,
    _IMAGE_NAME_NOISE,
    _IMAGE_NAME_TEXT_LIMIT,
    _LINK_LIMIT,
    _NON_NAME_CHARS_RE,
    _RETINA_SUFFIX_RE,
    _SCRIPT_BLOCK_RE,
    _decode,
    _image_metadata,
    _image_raw_url,
    _image_slug,
    _is_external,
    _json_ld,
    _link_role,
    _page_metadata,
    _parse,
    _raw_script_text,
    _resolve_http,
    _surface_fields,
    surface_fields,
)
from crawl.adapters.markdown import render_markdown
from crawl.appconfig import env_flag
from crawl.ports import ExtractPort, ExtractRecord

# SPA shells hide content in route-data. The gate is the min plain-text len
# below which we treat the page as a shell worth mining offline; it covers
# shells longer than a thrown-away fragment but far shorter than a body, so
# the old 200-char bar was too tight for shells that still carry nothing.
_SPA_ROUTE_DATA_THRESHOLD = 800

# Keys from the trafilatura JSON payload that are not metadata fields.
_NON_FIELDS = frozenset({"text", "raw_text", "comments", "title", "fingerprint"})

# Bounds for the derived DOM surface: markup must not grow the result.

# Image-name surface: alt text and URL slugs name things prose never mentions
# (customer logos, dock icons), so they ship as a bounded field plus a bounded
# rendering in the scored text. Generic and hash-only filenames are noise.
# 600 -> 200 renders adds +0.0061 marginal F1 in the combined budget
# sweep; dropping the render entirely costs +0.0051 and 200 -> 100 is
# +0.0024; the full 1,497-page benchmark confirms 0.7951 -> 0.7988 with
# the meta surface and the label unchanged.

# Rich pages append route-data strings the static DOM never renders. The
# append is a labelled supplement, not a second copy of the page: beyond a
# short head it is hydration noise the reference does not contain. Measured
# on the 1,497-page extraction benchmark (replay anchored to this port):
# 12000 -> 1000 chars with include_links off and the shell gate at 2048
# lifts macro F1 0.6492 -> 0.7198; the [route data] label and the
# sparse-shell replace path are unchanged. 1000 -> 250 adds +0.0052 macro
# F1 at -0.27 recall points, and 250 -> 100 adds +0.0015 more, label kept.
_ROUTE_DATA_APPEND_LIMIT = 100
_ROUTE_DATA_LABEL = "[route data]"

# Thin-extraction recovery: trafilatura under 2% of a large raw body means it
# missed most of the page; the lxml floor already holds those same bytes.
_THIN_RATIO = 0.02
_THIN_MIN_HTML = 5000
# On mega DOMs the lxml floor is the junk the region detector was meant to
# exclude (cart drawers, item grids), so the swap trades real content for it.
# Measured on the 1,497-page extraction benchmark (replay anchored to
# this port byte for byte): bodies over this bound never benefit; skipping
# wins ~350 pages, loses ~66, macro F1 0.6151 -> 0.6494.
_THIN_SWAP_MAX_HTML = 65_536

# Deep-body windows recover content trafilatura truncated; once it already
# shipped a full article on a large DOM the h2/h3/table windows are catalog
# scaffolding on product and collection pages. The DOM half keeps the recovery
# path for small pages whose extraction is a nav dump (the documented fixture):
# the skip needs both, so a long extraction alone never blocks it. On the
# 210-page budget subset, skip-on-both scores the same as the text-only
# skip (0.4316 macro F1, 1 worse / 1 better) with recovery intact.
_DEEPBODY_MAX_TEXT = 8_192
_DEEPBODY_SKIP_MIN_HTML = 100_000
# Tight deep-body budget for pages whose extraction already covers the prose
# (recovery_mode): the h2 windows are then scaffolding the primary carried,
# not recovery, so the pass is suppressed outright. A stub keeps the full
# 20k pass because the windows may be its only content. On the 677-page
# over-ship slice: 20000 -> 0 is +0.0832 / +0.0159 macro F1 at 341/33 and
# 67/45 win/lose, against +0.0322 / +0.0096 at 1000; the full-dataset
# recall cost decides it.
_DEEPBODY_TIGHT_ADDED = 0

# Primary extraction call. Trafilatura's link targets are the shell's
# anchor soup; the scored prose does not need them (links and links_meta
# come from _surface_fields). Measured on the 1,497-page benchmark's
# anchored replay: include_links off adds +0.0206 macro F1 alone and
# +0.0558 with the shell gate, recall within budget.
# Thread pages keep their replies: with comments off trafilatura prunes the
# comment containers outright, so a forum ships only its nav/OP shell. A/B
# on the severe-under rows: whole-page visible text holds 0.81 / 0.95 of
# the reference while trafilatura's pick holds 0.19 / 0.22; turning this on
# routes the posts back into `text` (trafilatura's own default) at
# +0.0057 on the 210-page subset and +0.0824 on the 49 severe-under rows.
_EXTRACT_KWARGS: Mapping[str, Any] = MappingProxyType({
    "output_format": "json",
    "include_links": False,
    "include_tables": True,
    "include_comments": True,
    "with_metadata": True,
    "date_extraction_params": {"extensive_search": False, "original_date": True},
})

# bare_extraction with a python-format document skips trafilatura's tail
# work (the simhash fingerprint over the whole raw text, the JSON
# serialization); /crawl discards the fingerprint (see _NON_FIELDS), so
# computing it was provably dead work. Same extraction core, no JSON
# round-trip. quality fingerprint in bench/perf.py guards the switch.
_BARE_KWARGS: Mapping[str, Any] = MappingProxyType({
    "output_format": "python",
    "include_links": False,
    "include_tables": True,
    "include_comments": True,
    "with_metadata": True,
    "date_extraction_params": {"extensive_search": False, "original_date": True},
})


# The fusion exists for nav/footer shells (label scale). A "shell" longer than
# this is a mis-detected region, not a nav; fusing it ships junk. Measured on
# the 1,497-page benchmark: skipping over-long shells is free (0 pages
# worse, 21 better); 8192 -> 1024 adds +0.0055 macro F1 (0 pages worse /
# 7 better) and 1024 -> 256 adds +0.0022 more, the short-shell fusion
# path unchanged.
_SITE_SHELL_MAX_CHARS = 256


def _site_shell_text(html: str) -> str:
    """Visible text of the page shell: <nav>, <footer> and <address>.

    Bounded, DOM-only, no script/style. Returns "" when absent.
    """
    document = _parse(html)
    if document is None:
        return ""
    # Nav/footer/address shells, minus script/style: only visible text counts.
    chunks = document.xpath(
        ".//nav//text() | .//footer//text() | .//address//text()"
    )
    shell = "".join(chunks)
    words = " ".join(shell.split())
    return words if len(words.split()) >= 2 else ""


def _json_surface(body_text: str) -> ExtractRecord | None:
    """Structured record for a JSON body: parsed scalars as text.

    API responses and data endpoints are first-class crawl targets, but the
    HTML extractor yields nothing for them. Parse only recognized JSON
    (never execute or regex-scrape), walk scalar strings, and surface them
    with their keys as context. Returns None for anything that is not JSON.
    """
    stripped = body_text.lstrip()
    if stripped[:1] not in ("{", "["):
        return None
    try:
        obj = json.loads(stripped)
    except ValueError:
        return None
    if not isinstance(obj, (dict, list)):
        return None
    scalars: list[str] = []

    def _walk(node: Any, depth: int = 0) -> None:
        if depth > 12 or len(scalars) >= 200:
            return
        if isinstance(node, str):
            text = " ".join(node.split())
            if text:
                scalars.append(text)
        elif isinstance(node, dict):
            for key, value in node.items():
                if isinstance(value, (str, int, float, bool)):
                    scalars.append(f"{key}: {value}")
                else:
                    _walk(value, depth + 1)
        elif isinstance(node, list):
            for item in node:
                _walk(item, depth + 1)

    _walk(obj)
    if not scalars:
        return None
    text = " ".join(scalars)[:200_000]
    return ExtractRecord(text=text, markdown=text)


def _plain_text_surface(body_text: str) -> ExtractRecord | None:
    """Record for a tag-less text body (text/plain, .txt, CSV).

    A body with no markup and no JSON has no HTML surface: its text IS the
    content. Bounded like the other surfaces.
    """
    stripped = body_text.strip()
    if not stripped or "<" in stripped[:1024] or len(stripped) < 8:
        return None
    text = " ".join(stripped.split())[:250_000]
    return ExtractRecord(text=text, markdown=text)


# Catalog lane: an extraction that is mostly site chrome cannot carry the
# page's own grid. Re-extract once with chrome removed and keep the result
# only when it survives the length floor. Measured on the 1,497-page dev
# split: +0.0059 macro F1; article/documentation classifier lanes never
# enter the lane, so their output is byte-identical.
# Addition-rate ceiling: a re-extract may not introduce more distinct token
# types than 10% of the baseline's token count. Chosen on the dev split only:
# 0.10-0.20 is a flat region there (worst half +0.0021..+0.0023), so the
# exact value is not load-bearing.

# Wave-3 subtractive trim: on pages whose final extraction is still at
# least _TRIM_CHROME_RATIO chrome tokens, drop newline blocks of at least
# _TRIM_MIN_BLOCK_WORDS words whose tokens are at least _TRIM_LINK_DENSITY
# whole-anchor labels. Chosen on the 1,497-page dev split by worst
# file_id-hash half after pinning the empty-reference pages: 0.7 x 8 at the
# 0.32 gate is +0.0002 / +0.0002, and the t 0.6-0.7 x min 6-8 x gate
# 0.28-0.32 region is positive on both halves. A first pass showed
# +0.0030, but that was 5 pages whose reference is empty: the trim emptied
# them and the scorer awards 1.0 for empty-vs-empty. The non-empty guard
# below removes that artifact. The trim only removes, so the addition
# ceiling above cannot fire.
# Longer anchors are prose links, not nav labels; they never count.

# Wave-5 final-text shape alignment: extraction can render one DOM region
# twice (product grid, event block, forum table). A later run of at least
# _SHAPE_MIN_RUN_UNITS sentences that repeats an earlier run verbatim, and
# carries at least _SHAPE_MIN_RUN_TOKENS tokens, collapses to its first
# occurrence; a lone repeat survives because lists, quotes and headings
# repeat lines on purpose. Chosen on the 1,497-page dev split by worst
# file_id-hash half: 2 units x 20 tokens with a 20-token removal floor is
# +0.0026 / +0.0046, and the 1-3 unit x 0-80 token neighbourhood is flat
# and positive on both halves.


# Structural chrome, never site-specific CSS: nav/footer, pager and
# breadcrumb rails, and form containers that only carry controls.






















class TrafilaturaExtractPort(ExtractPort):
    """trafilatura for title, text and metadata, lxml for tables and floor."""

    def extract(self, body: bytes, url: str) -> ExtractRecord:
        record = self._extract_base(body, url)
        if tree_mode() in ("listing", "service", "all") and b"<" in body:
            # Experimental content-tree slices (CRAWL_TREE_EXTRACT): each is
            # structure-gated and only replaces a shorter result.
            # Text surfaces only; blocks stay the primary's.
            mode = tree_mode()
            candidates = []
            if mode in ("listing", "all"):
                candidates.append(repeated_items(body))
            if mode in ("service", "all"):
                candidates.append(aggregate_sections(body))
            slice_text = max(candidates, key=len)
            if slice_text and len(slice_text) > len(record.text or ""):
                record = replace(record, text=slice_text,
                                 markdown=slice_text if record.markdown else record.markdown)
        if b"<" not in body:
            return record
        text = _collapse_repeated_regions(record.text or "")
        return record if text == (record.text or "") else replace(record, text=text)

    def _extract_base(self, body: bytes, url: str) -> ExtractRecord:
        record, document, chrome_text = self._extract_once_context(
            body, url, need_chrome=True
        )
        # A malformed URL is not lane material; classify raises on it.
        try:
            page_type = classify(url)["page_type"]
        except (ValueError, TypeError):
            return record
        if page_type in _CATALOG_NON_LANE_TYPES:
            return record
        html = _decode(body)
        if "<" not in html:
            return record
        if document is None:
            return record
        # One chrome read serves both thresholds: the document is unchanged
        # between them, and _chrome_text walks every nav/footer/list/form.
        # The document is the one _extract_once_context already parsed
        # (stripped of script/style/noscript/svg); chrome elements are not
        # inside those.
        ratio = _chrome_ratio(document, record.text, chrome_text)
        if ratio > _CATALOG_CHROME_RATIO:
            swapped = self._catalog_lane_swap(html, record, url)
            if swapped is not record:
                record = swapped
                ratio = _chrome_ratio(document, record.text, chrome_text)
        # The trim runs after every lane guard, on the record that won. It
        # only removes blocks, so the addition ceiling cannot fire on it.
        if ratio > _TRIM_CHROME_RATIO:
            record = _trim_chrome_blocks(document, record)
        return record

    def _catalog_lane_swap(
        self, html: str, record: ExtractRecord, url: str
    ) -> ExtractRecord:
        """Strip structural chrome and re-extract once; the guards decide.

        Returns the original record when the strip changed nothing, the
        length floor rejects a gutted swap, or the addition ceiling rejects
        a vocabulary-inventing one.
        """
        stripped = _strip_catalog_boilerplate(html)
        if stripped == html:
            return record
        # The stripped page is already a str; a utf-8 encode + decode
        # roundtrip is exact, so passing it straight through preserves the
        # bytes while skipping two full-page string copies.
        swapped, _, _ = self._extract_once_context(
            b"", url, html_override=stripped
        )
        # shortcut: alpha is the floor on how much of the original may go;
        # below it the strip gutted a page whose chrome was not the problem.
        if len(swapped.text) < _CATALOG_LEN_ALPHA * max(1, len(record.text)):
            return record
        # A swap that invents vocabulary the baseline never had is shipping
        # page furniture (rails, comment spam), not recovering content.
        if _addition_rate(record.text, swapped.text) > _CATALOG_ADDITION_MAX:
            # ...unless the baseline is itself junk. A chrome-dominated pick
            # holds a handful of token occurrences, so the rate's denominator
            # is tiny and any real recovery rates 2-8.5x the ceiling
            # (measured: WCXB 3067 shipped a 448-char Steam footer while the
            # swap carried 0.60 of the page). Adopt the swap when it moves
            # toward content: the baseline is majority chrome, the swap is
            # strictly less chrome, and the swap covers no less page prose.
            # The intended rejection (WCXB 4495: swap covers less) still fails.
            document = _parse(_strip_noise(html))
            if document is not None:
                chrome = _chrome_text(document)
                prose_texts = _prose_texts(document)
                base_chrome = _chrome_ratio(document, record.text, chrome)
                if (
                    base_chrome >= _CATALOG_JUNK_BASELINE_CHROME
                    and _chrome_ratio(document, swapped.text, chrome) < base_chrome
                    and prose_coverage(document, swapped.text, prose_texts)
                    >= prose_coverage(document, record.text, prose_texts)
                ):
                    return swapped
            return record
        return swapped

    def _extract_once(
        self, body: bytes, url: str, *, with_document: bool = False
    ) -> ExtractRecord | tuple[ExtractRecord, Any]:
        record, document, _ = self._extract_once_context(body, url)
        if with_document:
            return record, document
        return record

    def _extract_once_context(
        self,
        body: bytes,
        url: str,
        *,
        need_chrome: bool = False,
        html_override: str | None = None,
    ) -> tuple[ExtractRecord, Any, str]:
        # html_override: an already-decoded body (O11: the catalog swap's
        # stripped page). When given, body is ignored and no decode runs;
        # a utf-8 roundtrip is exact, so this is byte-identical.
        html = html_override if html_override is not None else _decode(body)
        # A JSON body is a structured record, not an HTML page: the HTML
        # extractor yields nothing for it, so surface the parsed scalars.
        # json.loads is the gate; a non-JSON body falls through to the HTML
        # path unchanged. The link/image surfaces stay present (as empty
        # lists) on every record: consumers rely on the always-present keys.
        if html.lstrip()[:1] in ("{", "["):
            json_record = _json_surface(html)
            if json_record is not None:
                json_record.fields.update(_surface_fields(html, url))
                return json_record, None, ""
        # Same for a tag-less text body (text/plain): the bytes are content.
        plain_record = _plain_text_surface(html)
        if plain_record is not None:
            plain_record.fields.update(_surface_fields(html, url))
            return plain_record, None, ""
        # Route data lives in scripts the strip removes; mine it from the raw
        # document first. deepbody and the lxml floor's script fallback also
        # read the raw document, so keep it alongside the reduced copy.
        raw_html = html
        html = _strip_noise(html)
        document = _parse(html)
        # The Rust extraction releases the GIL, so the independent DOM work
        # (region detection, route data, the lxml floor, prose gates, surface
        # fields, structured data and chrome) runs while it executes.
        # CRAWL_OVERLAP_DOM=0 restores the serial order.
        primary_future = None
        if env_flag("CRAWL_OVERLAP_DOM", True):
            primary_future = _SURFACE_POOL.submit(
                _trafilatura_surface, html, document=document
            )
        py_error: BaseException | None = None
        fallback: ExtractRecord | None = None
        prose_texts: list[str] = []
        surface: dict[str, Any] = {}
        structured_nodes: list[dict] = []
        chrome_text = ""
        mined_strings: list[str] = []
        selector: str | None = None
        try:
            # Detect once here and pass it down: detect_main_region is a
            # full-DOM pass, and the covering gate below needs the same region.
            if document is not None:
                selector = content_region.detect_main_region(html, document=document)
            mined_strings = datamine.extract_route_data(raw_html)
            fallback = _lxml_surface(
                html,
                raw_html,
                selector,
                document=_floor_document(document),
            )
            # One prose walk feeds every coverage gate below (thin recovery,
            # recovery_mode, covering_extraction): all three read the same DOM.
            prose_texts = _prose_texts(document) if document is not None else []
            surface = _surface_fields(html, url, document=document)
            structured_nodes = structured.jsonld(html) or structured.microdata(document)
            if need_chrome:
                chrome_text = _chrome_text(document) if document is not None else ""
        except BaseException as exc:  # noqa: BLE001 - re-raised after the worker join
            py_error = exc
        if primary_future is not None:
            primary = primary_future.result()
        else:
            primary = _trafilatura_surface(html, document=document)
        if py_error is not None:
            raise py_error
        assert fallback is not None
        primary = _recover_thin(
            primary, fallback, raw_html, document, prose_texts=prose_texts
        )
        record = merge_records({"trafilatura": primary, "lxml": fallback})
        # Supplements exist to recover prose the primary extraction dropped.
        # Judge the page once, on the extraction itself, and let every
        # supplement honour it: a covering extraction runs tight, a stub keeps
        # the recovery budget. DOM-only, so the gate is the same in both
        # languages.
        recovery = document is None or recovery_mode(
            document, record.text, prose_texts=prose_texts
        )
        # Pages that carry some prose but fall below recovery_mode's 0.5
        # coverage floor keep the full deepbody budget, and that budget is
        # where the contained over-ship excess lives. Drop the windows when
        # the primary covers the region.
        covering = bool(
            document is not None
            and selector is not None
            and covering_extraction(
                document,
                record.text,
                _region_text(document, selector),
                prose_texts=prose_texts,
            )
        )
        extended = (
            deepbody.extend(record.text, raw_html, document=document)
            if len(record.text) <= _DEEPBODY_MAX_TEXT
            or len(raw_html) <= _DEEPBODY_SKIP_MIN_HTML
            else record.text
        )
        if not recovery or covering:
            # Spare surface, not a second copy of the page: the extraction
            # already carries the prose, so the h2 windows are scaffolding.
            extended = extended[: len(record.text) + _DEEPBODY_TIGHT_ADDED]
        record = replace(record, text=extended)
        # Supporting-content labels (docs menus, sidebars, footer resources)
        # must survive the merge: when the primary text winner concatenated
        # them ('ProxyDeploying'), the properly spaced labels still ship.
        support = [b for b in record.blocks if b.get("source") == "supporting"]
        if support:
            support_text = blocks_text(support)
            if support_text and support_text.casefold() not in record.text.casefold():
                record = replace(record, text=f"{record.text} {support_text}".strip())
        record.fields.update(surface)
        # The page's own declared date wins over trafilatura's document
        # scan: modified, else published. A page that states its date is
        # not a page whose date needs guessing.
        if surface.get("page_date"):
            record.fields["date"] = surface["page_date"]
        # Microdata fills in only where JSON-LD found nothing, so the two
        # syntaxes never ship duplicate products and JSON-LD provenance wins.
        nodes = structured_nodes
        if nodes:
            record.fields["structured_data"] = nodes
            short = structured.summary(nodes, record.text)
            if short:
                record.fields["structured_summary"] = short
        # SPA shells hide content in route-data; mined from the raw document
        # before the strip, above. No extra requests. On a covering extraction
        # the payload is hydration noise, so the replace is capped; a stub
        # keeps the full payload (recovery_mode).
        if len(record.text.strip()) < _SPA_ROUTE_DATA_THRESHOLD:
            # The replace branch only fires on shells whose visible text is
            # under 800 chars; such a primary is below the 1,024-char stub
            # floor, so recovery_mode has already kept the full budget and
            # the payload (its only content) ships whole. A capped half here
            # would be dead code: the cap's precondition (recovery False)
            # cannot hold below the threshold.
            # Render-string shells build their DOM from concatenated JS
            # literals; those literals are the page's content when the
            # static mount is empty.
            shell_strings = mined_strings + (
                datamine.extract_script_literals(raw_html)
                if not mined_strings else []
            )
            capped = " ".join(shell_strings)
            if len(capped) > len(record.text.strip()):
                record = replace(record, text=capped, markdown=capped)
        elif mined_strings:
            # Rich page: route-data strings the static DOM does not render
            # (client-rendered sections, translation catalogs) are still
            # page content. Filter the string list, not the joined blob:
            # a joined blob iterates to characters and ships spaced char soup.
            text_cf = record.text.casefold()
            fresh = [s for s in mined_strings if s.casefold() not in text_cf]
            fresh_text = " ".join(fresh)[:_ROUTE_DATA_APPEND_LIMIT]
            if fresh_text:
                # Provenance label: this is the page's own inline route data,
                # not browser-rendered prose or a fetched mirror.
                record = replace(
                    record, text=f"{record.text} {_ROUTE_DATA_LABEL} {fresh_text}"
                )
        # The main-content extractor (trafilatura) prefers the body over the
        # shell: on short pages it keeps the title and a hero, dropping the
        # site navigation. Homepage scorers score those nav links as facts, so
        # the site shell is fused into the text surface here, not fetched
        # again. The gate is deliberately tight: once the body carries 2048
        # chars it already has the page, and the shell is the nav/footer
        # dump. Measured on the 1,497-page benchmark (anchored replay): the old
        # 16384 bar shipped 2K-16K of shell boilerplate onto catalog pages;
        # 2048 wins ~835 pages, loses 10, macro F1 0.6492 -> 0.6821.
        if len(record.text.strip()) < 2048:
            shell = _site_shell_text(html)
            if shell and len(shell) <= _SITE_SHELL_MAX_CHARS and len(shell.split()) >= 3:
                record = replace(record, text=record.text + " " + shell)
        # Image alt text and URL slugs name things the scored prose never
        # mentions (customer logos, dock icons). Ship the names the text still
        # lacks, labeled and bounded; names already in text are not repeated.
        names: list[str] = []
        text_cf = record.text.casefold()
        for entry in record.fields.get("images_meta") or []:
            name = str(entry.get("name") or "")
            if name and name.casefold() not in text_cf:
                text_cf += " " + name.casefold()
                names.append(name)
        if names:
            image_text = " ".join(names)[:_IMAGE_NAME_TEXT_LIMIT]
            record = replace(record, text=f"{record.text} Image names: {image_text}")
        return record, document, chrome_text


def _recover_thin(
    primary: ExtractRecord,
    fallback: ExtractRecord,
    html: str,
    document: lxml_html.HtmlElement | None = None,
    prose_texts: list[str] | None = None,
) -> ExtractRecord:
    """Swap in the lxml floor when trafilatura shipped under 2% of the body.

    The ratio is against the raw body, which is mostly shell, so a pick that
    already carries the prose can still look thin. prose_coverage is the same
    gate the supplements use; a covering pick is the answer, not a fragment.
    """
    text = primary.text
    if (
        document is not None
        and prose_coverage(document, text, prose_texts) >= _RECOVERY_COVERAGE
    ):
        return primary
    if (
        len(html) <= _THIN_MIN_HTML
        or len(text) >= _THIN_RATIO * len(html)
        or len(html) > _THIN_SWAP_MAX_HTML
    ):
        return primary
    if len(fallback.text) <= len(text):
        return primary
    return replace(primary, text=fallback.text)


_XBRL_HIDDEN_RE = re.compile(r"<ix:hidden\b.*?</ix:hidden\s*>", re.I | re.S)

# Real inline-XBRL filings spend ~50s in trafilatura on hidden context data.
# That metadata is not visible prose, so strip it from the extraction copy.
_XBRL_STRIP_MIN = 500 * 1024
_XBRL_INPUT_CAP = 8 * 1024 * 1024


def _extraction_html(html: str) -> str:
    if len(html) < _XBRL_STRIP_MIN or "<ix:hidden" not in html.lower():
        return html
    stripped = _XBRL_HIDDEN_RE.sub(" ", html)
    return stripped[:_XBRL_INPUT_CAP]


# Strip once at the top of extract() and feed every DOM consumer: text,
# markdown, floor, blocks, fields, tables, shell. Only the recovery paths
# keep raw_html: route data, deepbody windows, the script-only floor.
_STRIP_SELECTOR = "script, style, noscript, svg"
_STRIP_CHUNK = 64 * 1024
# A strip that leaves less than this share of the input has swallowed real
# content (the unclosed-tag pages), not noise: fall back to the input.
_STRIP_FLOOR_RATIO = 0.25


class _NoiseStripper:
    """Drop noise elements; keep JSON-bearing scripts the structured module reads."""

    def element(self, element: Any) -> None:
        if element.tag_name == "script" and "json" in (
            element.get_attribute("type") or ""
        ).lower():
            return
        element.remove()


def _strip_noise(html: str) -> str:
    """Stream-strip script/style/noscript/svg once; JSON-LD scripts survive."""
    if not html:
        return html
    try:
        import lolhtml

        sink = bytearray()
        rewriter = lolhtml.HTMLRewriter(sink.extend)
        rewriter.on(_STRIP_SELECTOR, _NoiseStripper())
        raw = html.encode("utf-8")
        for offset in range(0, len(raw), _STRIP_CHUNK):
            rewriter.write(raw[offset : offset + _STRIP_CHUNK])
        rewriter.end()
        # An unclosed <script>/<style> makes the parser treat the rest of the
        # page as its text, so the strip removes nearly everything (measured:
        # a Wikipedia variant with 5 script opens and 4 closes stripped to
        # 0.2% of its bytes and the extraction returned a stub; the same page
        # unstripped extracts 75k chars). A strip that removes the vast
        # majority has failed, not succeeded: a normal page keeps 60-96%.
        if len(sink) < _STRIP_FLOOR_RATIO * len(raw):
            return html
        return sink.decode("utf-8", errors="replace")
    except Exception:
        # Speed path only: an unavailable binding or a page lol-html rejects
        # must not break extraction, so the unstripped document is the floor.
        return html


# One worker runs the Rust extraction while the main thread does the
# independent DOM work. It holds no crawl data; tasks are short and
# synchronous. CRAWL_OVERLAP_DOM=0 keeps the call on the main thread.
_SURFACE_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="crawl-surface")


def _merge_comments(text: str, comments: str) -> str:
    """Trafilatura 2.4.0 moved comment text out of `text` into a separate
    payload field; comments are content in our contract (forum lanes assert
    the replies), so join them the way 2.3.1's dump did: after the body."""
    if not comments:
        return text
    return f"{text}\n{comments}".strip() if text else comments


def _trafilatura_surface(html: str, document: lxml_html.HtmlElement | None = None) -> ExtractRecord:
    if not html:
        return ExtractRecord()
    # the extraction allocates trees/strings in a storm; the cyclic GC's
    # generation pauses cost ~33 ms per large crawl and collect nothing
    # useful mid-run (measured 315 -> 282 ms). Disabled for the body,
    # restored after - NO explicit collect: a per-call gc.collect() walks
    # the whole heap and measured 129 ms/call, worse than the pauses.
    # CRAWL_DISABLE_GC=0 reverts.
    gc_was_enabled = gc.isenabled() and env_flag("CRAWL_DISABLE_GC", True)
    if gc_was_enabled:
        gc.disable()
    try:
        return _trafilatura_surface_body(html, document=document)
    finally:
        if gc_was_enabled:
            gc.enable()


_WORD_RE = re.compile(r"\w+")

# Content-level deadness markers: a 200 page that says it is gone or for sale.
# The field's checkers (lychee 0.24, muffet 2.11) flag only the HTTP status -
# measured: a parked page and a soft-404 both pass as alive. These markers are
# the detection they lack.



def _trafilatura_surface_body(
    html: str, document: lxml_html.HtmlElement | None = None
) -> ExtractRecord:
    data: dict = {}
    extraction_input: str | None = None  # set inside the try; None = not stripped yet
    markdown: str | None = None
    markdown_future = None
    try:
        extraction_input = _extraction_html(html)
        if not env_flag("CRAWL_NO_MARKDOWN"):
            markdown = render_markdown(html, pre_stripped=extraction_input)
        # NOTE (round 9): sharing this Document with the markdown field was
        # tried and REVERTED: extract() and bare_extraction() produce
        # DIFFERENT trees (the compare/dedup machinery strips link hrefs
        # and drops links), so the serialized markdown diverged on 25/25
        # real WCXB pages even though the two bench fixtures matched.
        # The markdown keeps its own extraction via render_markdown().
        import trafilatura

        trafilatura_patches.apply()
        doc = trafilatura.bare_extraction(
            extraction_input,
            fast=len(extraction_input) >= 500 * 1024,
            as_dict=False,
            **_BARE_KWARGS,
        )
        raw_doc = doc.as_dict() if doc is not None else {}
        # the python-format document carries process-local lxml trees
        # (body, commentsbody); keep only picklable scalars/lists so batch
        # workers and the cache can transport the fields
        data = {
            key: value for key, value in raw_doc.items()
            if isinstance(value, (str, int, float, list, dict, type(None)))
        }
        # the JSON tail renamed metadata description -> excerpt (pop, not
        # copy); bare_extraction's dict keeps the pre-rename name, so match
        # the field contract the JSON path established
        if data.get("description") and "excerpt" not in data:
            data["excerpt"] = data.pop("description")
    except Exception:
        data = {}
    finally:
        if markdown_future is not None:
            markdown = markdown_future.result()
    # one boundary parse serves both read-only consumers (title, tables);
    # the extraction path keeps its own parse (trafilatura mutates)
    if document is None:
        document = _parse(html)
    title = (data.get("title") or "").strip()
    source_title = _source_title(document)
    if source_title and title and title.lower() in html.lower():
        title = source_title
    # A meta/head title often carries a site suffix ("Headline | Site").
    # When an H1 is contained in it and the rest of the title is just a
    # separator-led site tag, the H1 is the clean headline. The remainder
    # check is load-bearing: a title that ADDS distinct words the H1
    # lacks ("kicker Headline") loses information if replaced. Measured
    # on 100 WCXB dev pages: exact title matches 25 -> 55, 0 exact
    # regressions (the fork's extract_dom_title idea, applied after the
    # <title> fallback).
    h1_title = _source_h1(document)
    if (
        h1_title
        and len(h1_title) > 5
        and title
        and h1_title.lower() in title.lower()
        and len(h1_title) >= 0.4 * len(title)
        and _site_tag_remainder(title, h1_title)
    ):
        title = h1_title
    fields = {
        key: value
        for key, value in data.items()
        if key not in _NON_FIELDS and value not in (None, "", [])
    }
    # The no-JS fallback detection: a page whose shipped text is mostly its
    # own <noscript> block delivered the fallback, not the page (the blind
    # review's python.org/doc finding: status ok, text = the "interactive
    # scripts did not run" fallback). The share is word-based and needs a
    # substantial noscript, so pages with a cookie-banner noscript stay ok.
    shipped = _merge_comments(data.get("text") or "", data.get("comments") or "")
    if document is not None and shipped:
        noscript_words: Counter[str] = Counter()
        for ns in document.iter("noscript"):
            noscript_words.update(_WORD_RE.findall(ns.text_content().lower()))
        if sum(noscript_words.values()) >= 40:
            shipped_words = Counter(_WORD_RE.findall(shipped.lower()))
            covered = sum(min(c, noscript_words[w]) for w, c in shipped_words.items())
            if shipped_words and covered / sum(shipped_words.values()) > 0.6:
                fields["degraded"] = "noscript-fallback: the text is mostly the page's no-script block"
    # Content-level deadness: a 200 that says it is gone or parked (lychee and
    # muffet pass both as alive - measured on the crafted page). The h1 rides
    # along so a rich soft-404 ("Page not found" wrapped in help-centre
    # chrome) is caught by its own headline, not just by short-page markers.
    if (dead := _dead_site_marker(shipped, title, _source_h1(document))) and "degraded" not in fields:
        fields["degraded"] = dead
    # The bot-wall / boilerplate classes: a 200 whose shipped text is a wall's
    # script bundle or one repeated line (two blind-review findings).
    if (reason := _degraded_reason(shipped)) and "degraded" not in fields:
        fields["degraded"] = reason
    return ExtractRecord(
        title=title,
        text=_merge_comments(data.get("text") or "", data.get("comments") or ""),
        markdown=(
            ""
            if env_flag("CRAWL_NO_MARKDOWN")
            else (
                markdown
                if markdown is not None
                else render_markdown(html, pre_stripped=extraction_input)
            )
        ),
        tables=_tables(document),
        fields=fields,
    )






def _region_text(document: Any, selector: str) -> str:
    """Normalized text of the detected content region.

    Same shape the covering gate was calibrated on: the whole visible tree for
    a body selector, otherwise the union of every element it matches.
    """
    if selector == "body":
        return " ".join(document.text_content().split())
    try:
        hits = document.cssselect(selector)
    except Exception:  # noqa: BLE001 - an invalid selector is an empty region
        hits = []
    return " ".join(" ".join(hit.text_content().split()) for hit in hits)


def _source_title(document: Any) -> str:
    if document is None:
        return ""
    return (document.findtext(".//title") or "").strip()


def _source_h1(document: Any) -> str:
    if document is None:
        return ""
    headings = document.xpath("//h1")
    return " ".join(headings[0].text_content().split()) if headings else ""


_SITE_TAG_CHARS = " |·•—–:/~-"


def _site_tag_remainder(title: str, h1: str) -> bool:
    """True when the title is the H1 plus a separator-led site tag.

    'Headline | Site' or 'Site | Headline' -> True (the tag is chrome);
    'Kicker Headline' -> False (the extra words are page content).
    """
    idx = title.lower().find(h1.lower())
    if idx < 0:
        return False
    remainder = (title[:idx] + title[idx + len(h1):]).strip()
    if not remainder:
        return True
    return remainder[0] in _SITE_TAG_CHARS or remainder[-1] in _SITE_TAG_CHARS


def _tables(document: Any) -> list[dict[str, Any]]:
    if document is None:
        return []
    tables: list[dict[str, Any]] = []
    for table in document.xpath("//table[not(ancestor::table)]"):
        rows = []
        for row in table.xpath(".//tr"):
            cells = [
                " ".join(cell.text_content().split())
                for cell in row.xpath("./th|./td")
            ]
            if cells:
                rows.append(cells)
        if rows:
            tables.append({"rows": rows})
    return tables


























def _floor_document(document):
    """The document _lxml_surface may mutate.

    Default (no copy): the blocks walk reproduces the drop_tree scope via
    the _NON_TEXT_TAGS guards, so the boundary document is handed over
    unmutated and the ~1 ms deepcopy disappears (challenger round 2, F1).
    CRAWL_FLOOR_COPY=1 restores the copy+drop path.
    """
    if document is None or env_flag("CRAWL_FLOOR_COPY", False):
        return copy.deepcopy(document) if document is not None else None
    return document


def _lxml_surface(
    html: str,
    raw_html: str | None = None,
    selector: str | None = None,
    document: lxml_html.HtmlElement | None = None,
) -> ExtractRecord:
    if document is None:
        document = _parse(html)
        if document is None:
            return ExtractRecord()
    title = (document.findtext(".//title") or "").strip()
    if not title:
        title = _source_h1(document)
    if env_flag("CRAWL_FLOOR_COPY", False):
        # the copy+drop path: the caller handed us a sandboxed copy
        for element in document.xpath("//style|//script[@type='application/ld+json']"):
            element.drop_tree()
        for element in document.xpath("//script"):
            element.drop_tree()
    # Scope the text and structured blocks to the primary content region.
    # The detector returns a CSS selector or "body"; blocks are scoped there
    # so nav/footer/cookie banners never reach the scored text. Supporting
    # content (docs menus, sidebars, footer resources) is preserved as a
    # separate, bounded, source-labeled block set instead of being discarded
    # or mixed into the primary article.
    selector = selector if selector is not None else content_region.detect_main_region(html)
    region_roots = _region_roots(document, selector)
    blocks = structured_blocks(document, selector, roots=region_roots)
    support = supporting_blocks(document, selector, roots=region_roots)
    meta = _page_metadata(html, document=document)
    text = blocks_text(blocks)
    if support:
        support_text = blocks_text(support)
        if support_text:
            text = f"{text} {support_text}".strip() if text else support_text
    # The meta description is the page's own summary; on a page whose static
    # DOM lacks its rendered hero it is the only self-description available.
    # Appended once, deduped against text, never repeated in blocks.
    description = meta.get("description") or meta.get("og_description") or ""
    if description and description.casefold() not in text.casefold():
        text = f"{text} {description}".strip() if text else description
    if not text and raw_html:
        # Script-only SPA: the strip removed the page's only prose surface, so
        # read the raw document's script bodies once, here, where they are
        # needed. Every prose page skips this scan.
        script_text = _raw_script_text(raw_html)
        if script_text:
            text = script_text
    if not text and title:
        # Title-only page: the title is the page's entire content.
        text = title
    markdown = blocks_markdown(blocks)
    return ExtractRecord(
        title=title,
        text=text,
        markdown=markdown,
        blocks=blocks + support,
        metadata=meta,
    )