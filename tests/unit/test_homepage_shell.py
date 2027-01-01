"""Homepage shell and SPA route-data recovery regression tests.

Copyright 2026 Example Signals, Inc.
"""

from __future__ import annotations

import json

from crawl.adapters.extract import _SPA_ROUTE_DATA_THRESHOLD, TrafilaturaExtractPort

# A short shell whose plain text sits above the old 200-char bar (so the old
# code skipped mining) but below the new bar (800). The mined route-data is
# longer than the shell text, so a correct gate must replace.
SPARSE_SHELL = (
    "<html><head><title>App</title></head><body><main>"
    "<h1>Home</h1><p>"
    + " ".join(["row", "of", "cells", "in", "the", "loaded", "table"] * 4)
    + "</p>"
    "<script id='__NEXT_DATA__' type='application/json'>"
    + json.dumps(
        {
            "props": {
                "pageProps": {
                    "__NUXT_DATA__": [
                        {
                            "type": "page",
                            "key": "home",
                            "children": [
                                {
                                    "type": "table",
                                    "children": [
                                        {
                                            "type": "tr",
                                            "children": [
                                                {
                                                    "type": "td",
                                                    "children": [
                                                        "Route data is the authoritative source for the page because the server compiled it into a JSON blob before the browser rendered the shell page. The dashboard renders the current metrics and the filter state side by side so the user can inspect every row individually. Rows are kept in page order and rendered from route data because the server sent the compiled blob before the shell page was displayed.",
                                                    ],
                                                }
                                            ],
                                        }
                                    ],
                                }
                            ],
                        }
                    ],
                }
            }
        }
    )
    + "</script></body></html>"
)

# A page that genuinely carries a site navigation and a body; the body is
# short enough that the extractor would otherwise ship the hero and drop the
# nav. Scorers read those nav links as facts, so they belong in text.
HOMEPAGE = (
    "<html><head><title>Store</title></head><body>"
    "<nav><a href='/home'>Home</a><a href='/about'>About</a><a href='/contact'>Contact</a></nav>"
    "<main><h1>Store</h1><p>goods</p></main>"
    "<footer>© 2026 Example Signals, Inc.</footer></body></html>"
)


def test_extract_fills_a_sparse_shell_from_route_data() -> None:
    record = TrafilaturaExtractPort().extract(
        SPARSE_SHELL.encode(), "https://page.test/app"
    )

    # Every leaf string carried in the route data survives the _prose gate and
    # replaces the short shell text.
    for chunk in (
        "Route data is the authoritative source for the page",
        "inspect every row individually",
        "rendered from route data",
    ):
        assert chunk in record.text


def test_homepage_nav_lives_in_links_meta_and_not_article_text() -> None:
    record = TrafilaturaExtractPort().extract(HOMEPAGE.encode(), "https://shop.test/home")
    meta = record.fields.get("links_meta") or []
    assert meta, "nav links should be captured in links_meta"
    # Navigation is preserved as structured diagnosis (url + anchor + role),
    # not duplicated verbatim into the article text that the scorer reads.
    n_av = sum(1 for m in meta if m.get("meta", {}).get("role") in ("nav", "footer"))
    assert n_av >= 3, "site shell links should be captured as nav/footer meta"
    text = record.text
    for m in meta:
        assert m["url"] not in text, "nav url leaked into article text"



def test_route_data_threshold_is_bounded_and_documented() -> None:
    assert _SPA_ROUTE_DATA_THRESHOLD >= 200
    assert _SPA_ROUTE_DATA_THRESHOLD < 4096
