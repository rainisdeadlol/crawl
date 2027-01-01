"""Regression tests for nav links preservation (links / links_meta).

Covers the frozen homepage fixtures so the extraction keeps navigation links as
structured fields (URL + anchor text + role) instead of duplicating them into
article prose, which the scorer previously read as pollution and dropped.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from crawl.adapters.extract import TrafilaturaExtractPort  # noqa: E402

FIXTURES = ("home00", "home01", "spa01")
CORPUS = Path(__file__).resolve().parents[2] / ".work" / "corpus"


def _find_corpus_root() -> Path | None:
    """Locate the frozen corpus, or None when this box lacks it.

    The fixtures are baked into the benchmark harness at
    ``<harness>/.work/corpus`` and are not part of the crawl source tree, so
    the resolver walks from a few candidate roots instead of assuming a fixed
    relative parent. Absent corpus = skip (CI), never an error.
    """
    candidates = [CORPUS]
    harness = Path(os.environ.get("CRAWL_CORPUS_DIR") or "corpus-not-configured")
    if harness.exists():
        candidates.append(harness)
    cursor = Path(__file__).resolve()
    for _ in range(6):
        c = cursor / ".work" / "corpus"
        if c.is_dir():
            candidates.append(c)
        if cursor.parent == cursor:
            break
        cursor = cursor.parent
    for c in candidates:
        if (c / "home00.html").is_file():
            return c
    return None


@pytest.mark.parametrize("fixture", FIXTURES)
def test_links_meta_recovers_nav_url_anchor_and_role(fixture):
    corpus_root = _find_corpus_root()
    if corpus_root is None:
        pytest.skip("frozen corpus not present on this machine")
    html_path = corpus_root / f"{fixture}.html"
    assert html_path.is_file(), f"missing frozen fixture {html_path}"
    record = TrafilaturaExtractPort().extract(html_path.read_bytes(), f"https://example.test/{fixture}")
    links = record.fields.get("links") or []
    meta = record.fields.get("links_meta") or []
    assert links, f"{fixture}: no links extracted"
    assert meta, f"{fixture}: links_meta empty"

    # Every captured meta entry carries a resolvable URL and a role; anchor
    # text is best-effort (some anchors are icon-only and have empty text).
    assert all(
        isinstance(m.get("url"), str) and m.get("meta") for m in meta
    ), f"{fixture}: links_meta entry missing url/meta"
    assert all(m["meta"] and "role" in m["meta"] for m in meta), (
        f"{fixture}: links_meta meta lacks role"
    )

    # URL-only list stays the set of resolved URLs (backward compatibility).
    assert {m["url"] for m in meta} == set(links)

    # Article text must not embed the nav URLs as visible prose.
    text = record.text
    for m in meta:
        url = m["url"]
        assert url not in text, f"{fixture}: nav url {url} leaked into article text"
    assert "Links:" not in text, f"{fixture}: links section duplicated in article text"
