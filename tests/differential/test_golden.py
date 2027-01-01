"""Differential: recorded golden expectations versus live output on local HTML."""

import asyncio
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from crawl.api import CrawlRequest, crawl

PAGES = {
    "a.html": b"""<html><head><title>Golden Article One</title></head>
<body><p>GoldenAnchorAlpha sits in the first paragraph.</p>
<p>A second anchored phrase follows it.</p>
<a href="/next">next</a><table><tr><td>cell</td></tr></table></body></html>""",
    "b.html": b"""<html><head><title>Golden Docs Two</title></head>
<body><article><h1>Docs</h1><p>GoldenDocsAnchor describes the page.</p>
<p>More prose for the extraction path.</p><a href="/guide">guide</a></article></body></html>""",
    "c.html": b"""<html><head><title>Golden Report Three</title></head>
<body><h1>Report</h1><p>GoldenTableAnchor opens the report body.</p>
<table><tr><th>Metric</th><th>Value</th></tr><tr><td>rows</td><td>22</td></tr></table>
<a href="/report">report</a></body></html>""",
}

# Recorded expectations for these pages. Missing fields are real downgrades.
GOLDEN = {
    "a.html": {
        "title": "Golden Article One",
        "anchors": ["GoldenAnchorAlpha", "second anchored phrase"],
        "v1_fields": ("text", "title", "markdown", "links"),
    },
    "b.html": {
        "title": "Golden Docs Two",
        "anchors": ["GoldenDocsAnchor"],
        "v1_fields": ("text", "title", "markdown", "links"),
    },
    "c.html": {
        "title": "Golden Report Three",
        "anchors": ["GoldenTableAnchor"],
        "v1_fields": ("text", "title", "markdown", "links"),
    },
}

# Each intentional downgrade, with the reason it is accepted for now.
INTENTIONAL_DIFFERENCES = {
    ("a.html", "markdown"): "L13 markdown surface has not landed; pipeline returns title and text only",
    ("a.html", "links"): "L12 extraction surface has not landed; no link collection yet",
    ("b.html", "markdown"): "L13 markdown surface has not landed; pipeline returns title and text only",
    ("b.html", "links"): "L12 extraction surface has not landed; no link collection yet",
    ("c.html", "markdown"): "L13 markdown surface has not landed; pipeline returns title and text only",
    ("c.html", "links"): "L12 extraction surface has not landed; no link collection yet",
}


class _Handler(BaseHTTPRequestHandler):
    pages = PAGES

    def do_GET(self):
        page = self.pages.get(self.path.lstrip("/"))
        if page is None:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(page)))
        self.end_headers()
        self.wfile.write(page)

    def log_message(self, format, *args):
        pass


@pytest.fixture
def golden_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def crawl_page(base, name):
    request = CrawlRequest(
        schema_version=1,
        url=f"{base}/{name}",
        request_id=f"diff-{name}",
        allow_local_fixture=True,
    )
    return asyncio.run(crawl(request))


def diffs_for(name, actual_fields, golden, ledger):
    recorded = {}
    unexplained = []
    if actual_fields.get("title") != golden["title"]:
        unexplained.append((name, "title"))
    text = actual_fields.get("text") or ""
    for anchor in golden["anchors"]:
        if anchor not in text:
            unexplained.append((name, f"missing anchor {anchor!r}"))
    for field in golden["v1_fields"]:
        if not actual_fields.get(field):
            if (name, field) in ledger:
                recorded[(name, field)] = ledger[(name, field)]
            else:
                unexplained.append((name, field))
    return recorded, unexplained


def assert_explained(name, actual_fields, golden, ledger):
    recorded, unexplained = diffs_for(name, actual_fields, golden, ledger)
    assert not unexplained, f"{name}: unexplained differences {unexplained}"
    return recorded


def test_title_and_anchor_signal_survive(golden_server):
    assert set(PAGES) == set(GOLDEN)
    for name, golden in GOLDEN.items():
        result = crawl_page(golden_server, name)
        assert result.status == "ok", result.errors
        assert result.fields.get("title") == golden["title"]
        for anchor in golden["anchors"]:
            assert anchor in (result.fields.get("text") or ""), anchor


def test_every_observed_difference_is_recorded(golden_server, capsys):
    explained = 0
    for name, golden in GOLDEN.items():
        result = crawl_page(golden_server, name)
        assert result.status == "ok", result.errors
        recorded = assert_explained(
            name, result.fields, golden, INTENTIONAL_DIFFERENCES
        )
        explained += len(recorded)
        print(name, sorted(recorded))
    # Zero differences is parity, not vacuity; the seeded page still fails this gate.
    test_seeded_missing_anchor_fails()
    if explained:
        print(f"{explained} difference(s) recorded against the ledger")
    else:
        print("zero differences recorded: output matches the golden fixture")
    out = capsys.readouterr().out
    assert "a.html" in out and "c.html" in out
    if explained == 0:
        assert "zero differences recorded" in out


def test_recorded_differences_carry_a_reason():
    assert INTENTIONAL_DIFFERENCES
    for reason in INTENTIONAL_DIFFERENCES.values():
        assert isinstance(reason, str) and reason.strip()


def test_seeded_missing_anchor_fails():
    golden = GOLDEN["a.html"]
    with pytest.raises(AssertionError, match="unexplained"):
        assert_explained(
            "a.html",
            {"title": golden["title"], "text": "no matching content"},
            golden,
            INTENTIONAL_DIFFERENCES,
        )


def test_seeded_unrecorded_field_fails():
    golden = dict(GOLDEN["b.html"])
    golden["v1_fields"] = golden["v1_fields"] + ("date",)
    with pytest.raises(AssertionError, match="unexplained"):
        assert_explained(
            "b.html",
            {"title": golden["title"], "text": "GoldenDocsAnchor"},
            golden,
            INTENTIONAL_DIFFERENCES,
        )


def test_corpus_is_small_and_served_locally(golden_server):
    assert 2 <= len(GOLDEN) <= 5
    assert golden_server.startswith("http://127.0.0.1:")
