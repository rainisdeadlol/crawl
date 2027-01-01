"""Tests for the stdlib sitemap document parser (usp replacement)."""
import gzip

import pytest

from crawl._internal.sitemap import gunzip, sitemap_from_str

NS = 'xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"'


def test_urlset_pages():
    doc = sitemap_from_str(
        f"<urlset {NS}><url><loc>https://a.test/x</loc></url>"
        "<url><loc> https://a.test/y </loc></url></urlset>"
    )
    assert [p.url for p in doc.pages] == ["https://a.test/x", "https://a.test/y"]
    assert doc.sub_sitemaps == []


def test_sitemapindex_children():
    doc = sitemap_from_str(
        f'<sitemapindex {NS}><sitemap><loc>https://a.test/sm1.xml</loc></sitemap>'
        "</sitemapindex>"
    )
    assert [s.url for s in doc.sub_sitemaps] == ["https://a.test/sm1.xml"]
    assert doc.pages == []


def test_prefixed_namespace_is_still_parsed():
    doc = sitemap_from_str(
        '<sm:urlset xmlns:sm="http://www.sitemaps.org/schemas/sitemap/0.9">'
        "<sm:url><sm:loc>https://a.test/x</sm:loc></sm:url></sm:urlset>"
    )
    assert [p.url for p in doc.pages] == ["https://a.test/x"]


def test_no_namespace_is_still_parsed():
    doc = sitemap_from_str("<urlset><url><loc>https://a.test/x</loc></url></urlset>")
    assert [p.url for p in doc.pages] == ["https://a.test/x"]


def test_rss_items_become_pages():
    doc = sitemap_from_str(
        "<rss><channel><item><link>https://a.test/post-1</link></item>"
        "<item><link>https://a.test/post-2</link></item></channel></rss>"
    )
    assert [p.url for p in doc.pages] == ["https://a.test/post-1", "https://a.test/post-2"]


def test_atom_entries_use_href():
    doc = sitemap_from_str(
        '<feed xmlns="http://www.w3.org/2005/Atom">'
        '<entry><link href="https://a.test/e1"/></entry></feed>'
    )
    assert [p.url for p in doc.pages] == ["https://a.test/e1"]


def test_empty_loc_is_skipped():
    doc = sitemap_from_str(
        f"<urlset {NS}><url><loc>  </loc></url><url><loc>https://a.test/x</loc></url></urlset>"
    )
    assert [p.url for p in doc.pages] == ["https://a.test/x"]


def test_html_document_is_rejected():
    with pytest.raises(ValueError):
        sitemap_from_str("<html><body>hi</body></html>")


def test_malformed_xml_is_rejected():
    with pytest.raises(ValueError):
        sitemap_from_str("<urlset><url><loc>")


def test_doctype_bomb_is_rejected_before_parsing():
    bomb = (
        '<?xml version="1.0"?><!DOCTYPE urlset [<!ENTITY a "'
        + "x" * 1000
        + '">]><urlset><url><loc>&a;</loc></url></urlset>'
    )
    with pytest.raises(ValueError):
        sitemap_from_str(bomb)


def test_gzip_roundtrip():
    raw = b"<urlset></urlset>"
    assert gunzip(gzip.compress(raw), max_output_bytes=1024) == raw


def test_gzip_output_cap_is_enforced():
    bomb = gzip.compress(b"\x00" * 1_000_000)
    with pytest.raises(ValueError):
        gunzip(bomb, max_output_bytes=1000)


def test_gzip_corrupt_stream_is_rejected():
    with pytest.raises(ValueError):
        gunzip(b"\x1f\x8bnot really gzip", max_output_bytes=1024)
