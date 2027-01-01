"""BM25 block focus for the query branch.

``focus(text, links, query)`` splits text on blank lines, scores every block
with BM25 (k1=1.2, b=0.75) over the query's terms, keeps blocks at
``>= 0.5 * best`` in page order, and ranks links by the same IDF-weighted
term set. Import has no side effects and needs no ``install()`` call, so the
caller can wire one line into payload shaping and another into cache hits.
"""

from __future__ import annotations

import math
import re

_BM25_K1 = 1.2
_BM25_B = 0.75
_KEEP_RATIO = 0.5
_STEM = 6
_HEADING_WEIGHT = 0.25
_MAX_TERMS = 32
_MAX_BLOCKS = 200
_MAX_CHARS = 20_000

_LATIN_RE = re.compile(r"[A-Za-z0-9]+")
_CJK_RE = re.compile(
    r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uac00-\ud7af]{2,}"
)
_HEADING_RE = re.compile(r"^(#{1,6})\s+\S")

__all__ = ["focus"]


def _terms(text: str) -> list[str]:
    """Latin words on their first six letters; CJK runs as character pairs."""
    out = [match.group(0).lower()[:_STEM] for match in _LATIN_RE.finditer(text)]
    for run in _CJK_RE.findall(text):
        out.extend(run[i : i + 2] for i in range(len(run) - 1))
    return out


def _split_blocks(text: str) -> tuple[list[str], list[int], list[int | None]]:
    """Blank-line blocks with heading levels and the heading above each."""
    blocks: list[str] = []
    levels: list[int] = []
    heading_of: list[int | None] = []
    last_heading: int | None = None
    for chunk in re.split(r"\n\s*\n", text):
        block = chunk.strip()
        if not block:
            continue
        match = _HEADING_RE.match(block)
        if match:
            last_heading = len(blocks)
            levels.append(len(match.group(1)))
            heading_of.append(None)
        else:
            levels.append(0)
            heading_of.append(last_heading)
        blocks.append(block)
    return blocks, levels, heading_of


def _rank_links(links: list[str], wanted: list[str], idf: dict[str, float]) -> list[str]:
    """Rank links by IDF-weighted query-term matches; ties keep page order."""
    total = sum(idf.values())
    if not links or total <= 0:
        return links
    wanted_set = set(wanted)
    scored = sorted(
        enumerate(links),
        key=lambda item: (
            -sum(idf[term] for term in wanted_set & set(_terms(item[1]))) / total,
            item[0],
        ),
    )
    return [link for _, link in scored]


def focus(text: str, links: list[str], query: str) -> tuple[str, list[str]]:
    """Return ``(focused_text, ranked_links)`` for one page.

    Input with no query, no blocks, no matching block, or over the size
    bounds comes back unchanged.
    """
    out_links = list(links)
    wanted = list(dict.fromkeys(_terms(query)))[:_MAX_TERMS]
    if not text or not wanted:
        return text, out_links
    # shortcut: over-bound input is skipped, not truncated, because an
    # unscored tail could hold the best block; window the pass if that bites
    if len(text) > _MAX_CHARS:
        return text, out_links
    blocks, levels, heading_of = _split_blocks(text)
    if not blocks or len(blocks) > _MAX_BLOCKS:
        return text, out_links

    # Document frequency counts each block's own terms: a heading boosts a
    # block's score but is not index content, so a page-wide heading cannot
    # make every block contain its words and erase their discrimination.
    own_tfs: list[dict[str, float]] = []
    score_tfs: list[dict[str, float]] = []
    for index, block in enumerate(blocks):
        own: dict[str, float] = {}
        for term in _terms(block):
            own[term] = own.get(term, 0.0) + 1.0
        score_tf = dict(own)
        heading = heading_of[index]
        if heading is not None:
            for term in _terms(blocks[heading]):
                score_tf[term] = score_tf.get(term, 0.0) + _HEADING_WEIGHT
        own_tfs.append(own)
        score_tfs.append(score_tf)

    doc_count = len(score_tfs)
    df = {term: sum(1 for tf in own_tfs if tf.get(term)) for term in wanted}
    idf = {
        term: math.log(1.0 + (doc_count - df[term] + 0.5) / (df[term] + 0.5))
        for term in wanted
    }
    lengths = [sum(tf.values()) for tf in score_tfs]
    avgdl = (sum(lengths) / doc_count) or 1.0

    scores: list[float] = []
    for tf, length in zip(score_tfs, lengths, strict=True):
        norm = _BM25_K1 * (1.0 - _BM25_B + _BM25_B * length / avgdl)
        scores.append(
            sum(
                idf[term] * (tf[term] * (_BM25_K1 + 1.0)) / (tf[term] + norm)
                for term in wanted
                if tf.get(term)
            )
        )
    best = max(scores, default=0.0)
    if best <= 0.0:
        return text, out_links

    keep = [score >= best * _KEEP_RATIO for score in scores]
    for index, kept in enumerate(keep):
        heading = heading_of[index]
        if kept and heading is not None:
            keep[heading] = True
    for index, level in enumerate(levels):
        if level == 1:
            keep[index] = True
            break

    focused = "\n\n".join(
        block for block, kept in zip(blocks, keep, strict=True) if kept
    )
    return focused or text, _rank_links(out_links, wanted, idf)
