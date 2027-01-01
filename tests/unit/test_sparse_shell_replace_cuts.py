"""Over-ship cuts on the sparse-shell route-data replace.

Red-first fixture for the route-data replace bound. The sparse-shell replace
path swaps a tiny static shell for the page's route-data prose; on pages
where the reference is the headline that swap ships the whole payload. The
cut bounds only that replace: the labelled ``[route data]`` append on rich
pages is a different branch and keeps its 100-char head.
"""

from __future__ import annotations

import json

from crawl.adapters.extract import TrafilaturaExtractPort

# 1,000 chars of real ASCII prose: passes datamine._prose (20-1,500 chars,
# three 4+ letter words) and is far over any cap worth measuring.
_ROUTE_PROSE = "word " * 200


def _sparse_shell() -> bytes:
    payload = json.dumps({"article": _ROUTE_PROSE})
    return (
        "<!doctype html><html><head><title>Sparse</title></head>"
        "<body><h1>Sparse</h1><p>tiny.</p>"
        f"<script>window.__STATE__ = {payload};</script>"
        "</body></html>"
    ).encode()


def test_sparse_shell_route_replace_ships_the_full_payload() -> None:
    # The replace branch fires only on shells whose visible text is under
    # 800 chars; such a primary sits below the 1,024-char stub floor, so
    # recovery_mode keeps the full budget and the payload (its only
    # content) ships whole. The old capped variant was dead code - its
    # precondition (recovery False) cannot hold below the threshold.
    record = TrafilaturaExtractPort().extract(_sparse_shell(), "https://spa.test/shell")

    assert "word word word" in record.text, "the route-data head must still ship"
    assert len(record.text) > 500, "a stub shell keeps the full route payload"


def test_route_replace_cap_leaves_the_labelled_append_alone() -> None:
    # Rich page: the route branch is the labelled append, not the sparse
    # replace. The append head must ship untruncated by any replace-cap
    # thinking: the append budget is _ROUTE_DATA_APPEND_LIMIT's own contract.
    paragraphs = "".join(
        f"<p>Article sentence number {i} carries ordinary reporting words about "
        "the investigation and its documented findings.</p>"
        for i in range(60)
    )
    route_strings = [
        (
            f"Hydration caption number {i} the static shell never renders and the "
            "server compiled into the page payload before delivery to the client."
        )
        for i in range(12)
    ]
    payload = {"props": {"pageProps": {"captions": route_strings}}}
    html = (
        "<html><head><title>Report</title></head><body><article>"
        f"{paragraphs}"
        "</article>"
        f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(payload)}</script>'
        "</body></html>"
    )

    record = TrafilaturaExtractPort().extract(html.encode(), "https://report.test/story")

    assert "[route data]" in record.text, "the route-data head must keep its label"
    tail = record.text.split("[route data]", 1)[1].strip()
    assert len(tail) >= 90, "the replace cap must not shrink the labelled append"
    assert "Article sentence number 0" in record.text, "the visible article must stay"
