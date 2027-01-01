"""HTML to markdown."""
from __future__ import annotations

import re

from crawl import appconfig

_MODE_ENV = "CRAWL_WMB_MD_MODE"
MD_MODES = ("default", "official_h2t", "no_links")
_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")


def _collapse_blank_lines(markdown: str) -> str:
    """Collapse runs of blank lines outside fenced code blocks to one blank line.

    Python trafilatura 2.4.0 emits a triple newline around an empty block
    (for example ``<p>\\u200d</p>``) on 15 of the 1,497 WCXB dev pages; the
    former Rust accelerator serialized the same pages with a normal paragraph
    break. Both surfaces normalize to one blank line so /crawl's Markdown
    contract holds either way.
    """
    out: list[str] = []
    fence: str | None = None
    blank = 0
    for line in markdown.split("\n"):
        match = _FENCE_RE.match(line)
        if match:
            marker = match.group(1)
            if fence is None:
                fence = marker[0]
            elif marker[0] == fence:
                fence = None
            if blank and out:
                out.append("")
            blank = 0
            out.append(line)
            continue
        if fence is not None:
            out.append(line)
            continue
        if not line.strip():
            blank += 1
            continue
        if blank and out:
            out.append("")
        blank = 0
        out.append(line)
    return "\n".join(out)


def _resolve_mode(mode: str | None) -> str:
    """Flag selects the surface; a typo is a config error, not a silent floor."""
    selected = (str(appconfig.value(_MODE_ENV, "default")) if mode is None else mode)
    if selected not in MD_MODES:
        raise ValueError(
            f"{_MODE_ENV}={selected!r} is not a valid markdown mode "
            "(use default, official_h2t or no_links)"
        )
    return selected


def render_markdown(html: str, mode: str | None = None, *, pre_stripped: str | None = None) -> str:
    """trafilatura markdown, stripped lxml text as floor.

    Large SEC inline-XBRL pages put hidden context facts inside trafilatura's
    slow rescue path. Strip that metadata before extraction, as the text
    surface already does.

    CRAWL_WMB_MD_MODE picks the surface: default keeps links (the shipped
    renderer), no_links drops them, official_h2t runs WebMainBench's canonical
    protocol (trafilatura HTML through html2text).
    """
    selected = _resolve_mode(mode)
    if not html.strip():
        return ""
    # pre_stripped: the caller already ran _extraction_html on this html
    # (the text pass did); re-stripping is idempotent but costs 11-63 ms
    # per call on XBRL-class pages, so the thread-through skips it.
    if pre_stripped is not None:
        html = pre_stripped
        if selected == "default":
            return _trafilatura_markdown(html, include_links=True, already_stripped=True)
        if selected == "no_links":
            return _trafilatura_markdown(html, include_links=False, already_stripped=True)
        return _official_h2t(html)
    if selected == "default":
        return _trafilatura_markdown(html, include_links=True)
    if selected == "no_links":
        return _trafilatura_markdown(html, include_links=False)
    return _official_h2t(html)


def _markdown_engine(html: str, include_links: bool, fast: bool) -> str | None:
    """The markdown extraction call."""
    import trafilatura

    return trafilatura.extract(
        html,
        output_format="markdown",
        include_tables=True,
        include_links=include_links,
        include_comments=False,
        fast=fast,
    )


_SUP_SUB_RE = re.compile(r"</?(?:sup|sub)>", re.I)
_INDENTED_ATX_RE = re.compile(r"^[ \t]+(#{1,3})[ \t]+")
_SOURCE_HEAD_RE = re.compile(r"<h([1-3])\b[^>]*>(.*?)</h\1>", re.S | re.I)
_TAG_RE = re.compile(r"<[^>]+>")
_ATX_RE = re.compile(r"^(#{1,3})[ \t]+")


def _norm(text: str) -> str:
    return " ".join(_TAG_RE.sub(" ", text).split())


def _postprocess(markdown: str, source_html: str | None) -> str:
    """Normalize trafilatura's markdown where it loses structure.

    Three upstream losses, each gated so well-formed pages are untouched:
    raw <sup>/<sub> tags survive conversion; headings nested in the source
    come back indented (4-space indent reads as a code block); on very
    short documents the baseline fallback drops heading markers entirely.
    """
    markdown = _SUP_SUB_RE.sub("", markdown)
    lines = markdown.split("\n")
    anchored = any(_ATX_RE.match(line) for line in lines)
    if anchored:
        lines = [_INDENTED_ATX_RE.sub(r"\1 ", line) for line in lines]
    elif source_html:
        wanted = [(int(m.group(1)), _norm(m.group(2)))
                  for m in _SOURCE_HEAD_RE.finditer(source_html)]
        wanted = [(lvl, txt) for lvl, txt in wanted if txt]
        if wanted:
            seen = {_norm(line) for line in lines}
            for lvl, txt in sorted(wanted, key=lambda w: -len(w[1])):
                if txt in seen:
                    lines = [f"{'#' * lvl} {line}" if _norm(line) == txt else line
                             for line in lines]
                    seen.discard(txt)
    return "\n".join(lines)


def _trafilatura_markdown(html: str, include_links: bool, already_stripped: bool = False) -> str:
    try:
        from crawl.adapters.extract import _extraction_html

        if not already_stripped:
            html = _extraction_html(html)
        markdown = _markdown_engine(html, include_links, len(html) >= 500 * 1024)
        if markdown and markdown.strip():
            return _collapse_blank_lines(
                _postprocess(markdown.strip(), html).strip()
            )
    except Exception:
        pass
    return _lxml_text(html)


def _official_h2t(html: str) -> str:
    """WebMainBench's canonical markdown: trafilatura HTML, then html2text."""
    # GPL-3.0-or-later and [wmb]-only: never on the default path.
    import html2text
    import trafilatura
    from trafilatura.settings import Extractor

    try:
        from crawl.adapters.extract import _extraction_html

        main = trafilatura.extract(
            _extraction_html(html), options=Extractor(output_format="html")
        )
        converter = html2text.HTML2Text(bodywidth=0)
        converter.ignore_links = True
        converter.ignore_images = True
        return converter.handle(main or "").strip()
    except Exception:
        return ""


def _lxml_text(html: str) -> str:
    try:
        from lxml import html as lxml_html

        document = lxml_html.fromstring(html)
        for node in document.xpath("//script|//style|//nav|//footer|//noscript"):
            node.drop_tree()
    except Exception:
        return ""
    return " ".join(document.text_content().split())
