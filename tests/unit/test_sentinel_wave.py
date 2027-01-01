"""Unit tests for the 2026-12-30 sentinel wave: metadata, date, literals, title."""
from __future__ import annotations

from crawl._internal.datamine import extract_script_literals
from crawl.adapters.extract import _site_tag_remainder
from crawl.adapters.extract_surface import _page_date, _page_metadata, _youtube_watch

SPA_SCRIPT = """<html><body><div id="app"></div><script>
setTimeout(function () {
  document.getElementById('app').innerHTML =
    '<article><h1>Delayed render article</h1>' +
    '<p>SENTINEL-SPA-DELAY This article body exists only after the ' +
    'client timer fires and the mount finally fills with prose.</p>' +
    '</article>';
}, 1200);
</script></body></html>"""


def test_script_literals_recover_concatenated_render_strings():
    out = extract_script_literals(SPA_SCRIPT)
    assert out and all("SENTINEL-SPA-DELAY" in s or "Delayed render" in s
                       for s in out), out
    # No tags or code survive: the prose floor holds.
    for s in out:
        assert "<" not in s and "setTimeout" not in s


def test_site_tag_remainder_separates_site_chrome_from_kickers():
    assert _site_tag_remainder("Headline | Site", "Headline")
    assert _site_tag_remainder("Site | Headline", "Headline")
    assert _site_tag_remainder("Headline", "Headline")
    # A kicker prefix carries words the H1 lacks: never replaced.
    assert not _site_tag_remainder("Kicker Headline continues here", "Headline continues here")


def test_page_metadata_is_faithful_with_arrays_for_duplicates():
    html = """<html><head>
    <meta name="description" content="one"><meta name="description" content="two">
    <meta name="citation_title" content="SENTINEL-CIT">
    <meta name="dc.creator" content="SENTINEL-DC">
    <meta name="parsely-tag" content="TAG-ONE"><meta name="parsely-tag" content="TAG-TWO">
    <meta name="viewport" content="width=device-width">
    </head><body></body></html>"""
    meta = _page_metadata(html)
    assert meta["description"] == "one two"
    assert meta["citation_title"] == "SENTINEL-CIT"
    assert meta["dc.creator"] == "SENTINEL-DC"
    assert meta["parsely-tag"] == ["TAG-ONE", "TAG-TWO"]
    assert "viewport" not in meta


def test_page_date_prefers_modified_then_published():
    assert _page_date(_tree('<meta property="article:modified_time" content="2026-10-30T16:20:00Z">'
                            '<meta property="article:published_time" content="2026-08-04">')) == "2026-10-30"
    assert _page_date(_tree('<meta property="article:published_time" content="2026-04-02">')) == "2026-04-02"
    assert _page_date(_tree("<p>no metas</p>")) == ""


def test_youtube_watch_normalization():
    assert _youtube_watch("https://www.youtube.com/embed/dQw4w9WgXcQ") == \
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert _youtube_watch("https://example.com/embed/x") == ""


def _tree(metas: str):
    from crawl.adapters.extract_surface import _parse
    return _parse(f"<html><head>{metas}</head><body></body></html>")
