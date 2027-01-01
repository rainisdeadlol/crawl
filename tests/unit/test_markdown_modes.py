"""Markdown surface modes: the shipped renderer, no_links, official_h2t."""
from __future__ import annotations

import sys

import pytest

from crawl.adapters import markdown
from crawl.adapters.extract import TrafilaturaExtractPort

LINK_HTML = "<h1>Title</h1><p>Hello <a href='https://example.test'>world</a>.</p>"

ARTICLE_HTML = """<html><head><title>Harbor Seals at Dawn</title></head><body><article>
<h1>Harbor Seals at Dawn</h1>
<p>Harbor seals haul out on the sandbar at first light, when the tide is low enough to
leave a strip of pale gravel exposed. The colony numbers in the dozens through summer
and thins to a handful once the pups enter the water. Disturbance at the wrong hour
pushes the animals back into the surf, and a single rushed approach can cost the group
a full day of rest.</p>
<p>Volunteers from the coastal lab count the animals from the dune path using
spotting scopes. Their <a href="https://example.test/study">2024 survey</a> recorded
the highest June numbers in a decade, and the report links the gain to colder water
and a steady herring run. The same report warns that kayaks inside the buoy line
remain the most frequent source of flushes.</p>
<table><thead><tr><th>Site</th><th>Count</th><th>Month</th></tr></thead>
<tbody><tr><td>North spit</td><td>42</td><td>June</td></tr>
<tr><td>South lagoon</td><td>17</td><td>June</td></tr>
<tr><td>Outer reef</td><td>9</td><td>July</td></tr></tbody></table>
<p>The best viewing window runs from May through August, on an incoming tide, from the
marked path above the high-water line. Visitors who stay quiet and keep dogs leashed
usually see the seals settle back onto the gravel within ten minutes. The site remains
closed during pupping week, and rangers close the upper path without notice when the
colony is bunched close to the dune.</p>
</article></body></html>"""

# Captured from the shipped renderer before this flag existed. Unset (or
# explicit "default") must reproduce these byte for byte.
DEFAULT_GOLDEN = {
    "link": 'Hello [world](https://example.test).',
    "article": '# Harbor Seals at Dawn\n\nHarbor seals haul out on the sandbar at first light, when the tide is low enough to leave a strip of pale gravel exposed. The colony numbers in the dozens through summer and thins to a handful once the pups enter the water. Disturbance at the wrong hour pushes the animals back into the surf, and a single rushed approach can cost the group a full day of rest.\n\nVolunteers from the coastal lab count the animals from the dune path using\nspotting scopes. Their [2024 survey](https://example.test/study) recorded\nthe highest June numbers in a decade, and the report links the gain to colder water\nand a steady herring run. The same report warns that kayaks inside the buoy line\nremain the most frequent source of flushes.\n\n| Site | Count | Month | \n|---|---|---|\n| North spit | 42 | June | \n| South lagoon | 17 | June | \n| Outer reef | 9 | July | \n\nThe best viewing window runs from May through August, on an incoming tide, from the marked path above the high-water line. Visitors who stay quiet and keep dogs leashed usually see the seals settle back onto the gravel within ten minutes. The site remains closed during pupping week, and rangers close the upper path without notice when the colony is bunched close to the dune.',
}

NO_LINKS_GOLDEN = {
    "link": 'Hello world.',
    "article": '# Harbor Seals at Dawn\n\nHarbor seals haul out on the sandbar at first light, when the tide is low enough to leave a strip of pale gravel exposed. The colony numbers in the dozens through summer and thins to a handful once the pups enter the water. Disturbance at the wrong hour pushes the animals back into the surf, and a single rushed approach can cost the group a full day of rest.\n\nVolunteers from the coastal lab count the animals from the dune path using spotting scopes. Their 2024 survey recorded the highest June numbers in a decade, and the report links the gain to colder water and a steady herring run. The same report warns that kayaks inside the buoy line remain the most frequent source of flushes.\n\n| Site | Count | Month | \n|---|---|---|\n| North spit | 42 | June | \n| South lagoon | 17 | June | \n| Outer reef | 9 | July | \n\nThe best viewing window runs from May through August, on an incoming tide, from the marked path above the high-water line. Visitors who stay quiet and keep dogs leashed usually see the seals settle back onto the gravel within ten minutes. The site remains closed during pupping week, and rangers close the upper path without notice when the colony is bunched close to the dune.',
}

OFFICIAL_H2T_GOLDEN = {
    "link": 'Hello world.',
    "article": '# Harbor Seals at Dawn\n\nHarbor seals haul out on the sandbar at first light, when the tide is low enough to leave a strip of pale gravel exposed. The colony numbers in the dozens through summer and thins to a handful once the pups enter the water. Disturbance at the wrong hour pushes the animals back into the surf, and a single rushed approach can cost the group a full day of rest.\n\nVolunteers from the coastal lab count the animals from the dune path using spotting scopes. Their 2024 survey recorded the highest June numbers in a decade, and the report links the gain to colder water and a steady herring run. The same report warns that kayaks inside the buoy line remain the most frequent source of flushes.\n\nSite | Count | Month  \n---|---|---  \nNorth spit | 42 | June  \nSouth lagoon | 17 | June  \nOuter reef | 9 | July  \n  \nThe best viewing window runs from May through August, on an incoming tide, from the marked path above the high-water line. Visitors who stay quiet and keep dogs leashed usually see the seals settle back onto the gravel within ten minutes. The site remains closed during pupping week, and rangers close the upper path without notice when the colony is bunched close to the dune.',
}


def test_unset_flag_is_byte_identical_to_the_shipped_renderer(monkeypatch):
    monkeypatch.delenv("CRAWL_WMB_MD_MODE", raising=False)
    assert markdown.render_markdown(LINK_HTML) == DEFAULT_GOLDEN["link"]
    assert markdown.render_markdown(ARTICLE_HTML) == DEFAULT_GOLDEN["article"]
    assert markdown.render_markdown(ARTICLE_HTML, mode="default") == DEFAULT_GOLDEN["article"]


def test_default_path_never_imports_html2text(monkeypatch):
    # None in sys.modules makes any attempt to import the package fail.
    monkeypatch.setitem(sys.modules, "html2text", None)
    assert markdown.render_markdown(ARTICLE_HTML) == DEFAULT_GOLDEN["article"]


def test_no_links_mode_strips_link_syntax(monkeypatch):
    monkeypatch.setenv("CRAWL_WMB_MD_MODE", "no_links")
    rendered = markdown.render_markdown(ARTICLE_HTML)
    assert rendered == NO_LINKS_GOLDEN["article"]
    assert "](" not in rendered
    assert "http" not in rendered


def test_official_h2t_is_the_canonical_html2text_surface(monkeypatch):
    pytest.importorskip("html2text", reason="install the [wmb] extra")
    monkeypatch.setenv("CRAWL_WMB_MD_MODE", "official_h2t")
    rendered = markdown.render_markdown(ARTICLE_HTML)
    assert rendered == OFFICIAL_H2T_GOLDEN["article"]
    assert "](" not in rendered
    assert "http" not in rendered
    # The table survives the protocol as a pipe table with its cell text.
    assert "Site | Count | Month" in rendered
    assert "North spit" in rendered and "42" in rendered


def test_unknown_mode_is_a_loud_error(monkeypatch):
    monkeypatch.setenv("CRAWL_WMB_MD_MODE", "mystery")
    with pytest.raises(ValueError, match="CRAWL_WMB_MD_MODE"):
        markdown.render_markdown(LINK_HTML)
    # The error fires before the empty-input shortcut, so it cannot hide.
    with pytest.raises(ValueError, match="CRAWL_WMB_MD_MODE"):
        markdown.render_markdown("   ")
    monkeypatch.delenv("CRAWL_WMB_MD_MODE", raising=False)
    with pytest.raises(ValueError, match="CRAWL_WMB_MD_MODE"):
        markdown.render_markdown(LINK_HTML, mode="mystery")


def test_mode_does_not_alter_the_text_surface(monkeypatch) -> None:
    pytest.importorskip("html2text", reason="install the [wmb] extra")
    body = ARTICLE_HTML.encode("utf-8")
    texts = {}
    markdowns = {}
    for mode in ("default", "no_links", "official_h2t"):
        monkeypatch.setenv("CRAWL_WMB_MD_MODE", mode)
        record = TrafilaturaExtractPort().extract(body, "https://example.test/seals")
        texts[mode] = record.text
        markdowns[mode] = record.markdown
    assert texts["default"] == texts["no_links"] == texts["official_h2t"]
    assert texts["default"]
    assert markdowns["no_links"] != markdowns["default"]
    assert markdowns["official_h2t"] != markdowns["default"]


def test_postprocess_unwraps_sup_sub_tags():
    # Footnote markers survive conversion as raw tags: a tag leak, not text.
    md = "Body<sup>[1]</sup> continues.\n\n<sub>small</sub>"
    assert markdown._postprocess(md, None) == "Body[1] continues.\n\nsmall"


def test_postprocess_dedents_indented_headings_only_when_anchored():
    # trafilatura mirrors nesting as indentation; a 4-space indent reads
    # as a code block, so an anchored heading run is dedented.
    md = "# Top\n\n    ## Nested"
    assert markdown._postprocess(md, None) == "# Top\n\n## Nested"
    # Without an anchored heading the indented # line may be real code.
    code = "    ## shell comment\n    echo hi"
    assert markdown._postprocess(code, None) == code


def test_postprocess_restores_headings_dropped_on_tiny_documents():
    # The baseline fallback on very short pages loses every heading
    # marker; the source's h1-h3 restore onto their own lines.
    source = "<h1>owner/repo</h1><p>README content here.</p>"
    md = "owner/repo\nREADME content here."
    assert markdown._postprocess(md, source) == "# owner/repo\nREADME content here."
    # A heading line that never made it to the output is not invented.
    assert markdown._postprocess("only body text.", source) == "only body text."


def test_postprocess_leaves_well_formed_pages_alone():
    md = "# Title\n\nBody text.\n\n## Section\n\nMore."
    assert markdown._postprocess(md, "<h1>Title</h1><h2>Section</h2>") == md
