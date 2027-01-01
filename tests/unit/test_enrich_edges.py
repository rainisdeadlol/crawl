"""Edge branches of crawl._internal.enrich: caps, malformed markup, fetch errors."""

import asyncio

from crawl._internal.enrich import (
    _MAX_ADDED,
    endpoint_urls,
    feed_items,
    oembed_url,
    recover,
    repair_tables,
    specialist,
)


def test_feed_items_returns_empty_for_html_and_malformed_xml():
    assert feed_items(b"<html><body>not a feed</body></html>") == []
    assert feed_items(b"<rss><channel><item><title>broken") == []


def test_feed_items_stops_once_added_budget_is_reached():
    body = (
        "<rss><channel>"
        + "".join(f"<item><title>{'x' * 2000}</title></item>" for _ in range(5))
        + "</channel></rss>"
    ).encode()
    lines = feed_items(body)
    assert len(lines) == 4
    assert sum(len(line) for line in lines) == _MAX_ADDED


def test_feed_items_skips_items_without_text():
    body = b'<rss><channel><item><title>   </title><link>x</link></item></channel></rss>'
    assert feed_items(body) == []


def test_repair_tables_returns_plain_html_untouched():
    html = "<p>no templates or spans here</p>"
    assert repair_tables(html) == html


def test_repair_tables_comment_only_document_is_returned_unchanged():
    # The guard passes on the rowspan mention, but parsing yields no root.
    html = "<!-- rowspan -->"
    assert repair_tables(html) == html


def test_repair_tables_inlines_template_bodies():
    html = "<table><tr><td><template><b>cell body</b></template></td></tr></table>"
    out = repair_tables(html)
    assert "<b>cell body</b>" in out
    assert "<template" not in out.lower()


def test_repair_tables_rowspan_edges():
    html = (
        "<table><tr>"
        '<td rowspan="abc">a</td>'
        '<td rowspan="1">b</td>'
        '<td rowspan="0">c</td>'
        '<td rowspan="2">d</td>'
        "</tr></table>"
    )
    out = repair_tables(html)
    assert 'rowspan="abc"' in out  # non-integer span is left alone
    assert 'rowspan="1"' in out  # span <= 1 is left alone
    assert 'rowspan="0"' in out
    assert 'rowspan="2"' not in out
    assert out.count("<td") == 5


def test_endpoint_urls_caps_dedupes_and_excludes_other_origins():
    html = (
        '<script>fetch("/a.json")</script>'
        '<script>fetch("/a.json")</script>'
        '<script>fetch("https://cdn.example.com/b.json")</script>'
        '<script>fetch("/c.json")</script>'
        '<script>fetch("/d.json")</script>'
    )
    urls = endpoint_urls(html, "https://example.com/page")
    assert urls == [
        "https://example.com/a.json",
        "https://example.com/c.json",
        "https://example.com/d.json",
    ]


def test_oembed_url_requires_rel_before_type_and_an_href():
    good = '<link rel="alternate" type="application/json+oembed" href="/oembed.json">'
    assert oembed_url(good) == "/oembed.json"
    assert oembed_url('<link type="application/json+oembed" rel="alternate" href="/x">') == ""
    assert oembed_url('<link rel="alternate" type="application/json+oembed">') == ""
    assert oembed_url("<p>none</p>") == ""


def test_specialist_treats_non_object_json_as_empty():
    # /products/ + .js gates the JSON path; a JSON list is not an object.
    assert specialist("https://cdn.example.com/products/a.js", b"[1,2,3]", "<html/>") == ""


def test_specialist_reads_item_variants_from_product_payloads():
    body = (
        b'{"items":[{"title":"Item A","name":"N","text":"T"},'
        b'{"title":7,"name":null,"text":"only text"}]}'
    )
    text = specialist("https://cdn.example.com/products/a.js", body, "<html/>")
    assert text == "Item A N T 7 only text"


def test_specialist_joins_feed_items_for_rss_urls():
    body = b'<rss><channel><item><title>One</title><description>Two</description></item></channel></rss>'
    assert specialist("https://example.com/feed.rss", body, "<html/>") == "One Two"
    assert specialist("https://example.com/feed", body, "<html/>") == "One Two"
    assert specialist("https://example.com/index.html", body, "<html/>") == ""


async def _recover(*, html, body, base_url, failing=()):
    async def fetch(url):
        if url in failing:
            raise RuntimeError(f"boom: {url}")
        responses = {
            "https://example.com/data.json": b'{"title":"API"}',
            "https://example.com/empty.json": b"",
            "https://example.com/raw.txt": b"raw payload",
            "https://example.com/api/timedtext?v=abcdef123&lang=en": b"<text>hello there</text>",
            "https://example.com/embed.html": b"<p>embedded</p>",
            "https://example.com/oembed.json": b'{"title":"clip"}',
        }
        return responses[url]

    return await recover(html=html, body=body, base_url=base_url, fetch=fetch)


def test_recover_collects_every_source_when_fetches_succeed():
    rss = b'<rss><channel><item><title>Feed item</title></item></channel></rss>'
    html = (
        '<script>fetch("/data.json")</script>'
        '<script>fetch("/empty.json")</script>'
        '<iframe src="/embed.html"></iframe>'
        '<link rel="alternate" type="application/json+oembed" href="/oembed.json">'
    )
    extra = asyncio.run(
        _recover(html=html, body=rss, base_url="https://example.com/watch?v=abcdef123")
    )
    assert extra["feed"] == "Feed item"
    assert extra["api"] == "\nAPI"  # empty payload is skipped
    assert extra["transcript"] == "hello there"
    assert "embedded" in extra["iframe"]
    assert "clip" in extra["oembed"]


def test_recover_falls_back_to_decoded_bytes_when_payload_is_not_json():
    rss = b"<rss><channel></channel></rss>"
    html = '<script>fetch("https://example.com/raw.txt")</script>'
    extra = asyncio.run(_recover(html=html, body=rss, base_url="https://example.com/page"))
    assert extra["api"] == "\nraw payload"


def test_recover_tolerates_every_fetch_failing():
    rss = b'<rss><channel><item><title>Only feed</title></item></channel></rss>'
    html = (
        '<script>fetch("/data.json")</script>'
        '<iframe src="/embed.html"></iframe>'
        '<link rel="alternate" type="application/json+oembed" href="/oembed.json">'
    )
    failing = (
        "https://example.com/data.json",
        "https://example.com/api/timedtext?v=abcdef123&lang=en",
        "https://example.com/embed.html",
        "https://example.com/oembed.json",
    )
    extra = asyncio.run(
        _recover(
            html=html,
            body=rss,
            base_url="https://example.com/watch?v=abcdef123",
            failing=failing,
        )
    )
    assert extra == {"feed": "Only feed"}


def test_recover_without_video_or_iframe_or_oembed_skips_those_paths():
    rss = b"<rss><channel></channel></rss>"
    extra = asyncio.run(_recover(html="<p>plain</p>", body=rss, base_url="https://example.com/"))
    assert extra == {}


def test_recover_accepts_fetch_returning_empty_bytes():
    rss = b"<rss><channel></channel></rss>"
    extra = asyncio.run(
        _recover(
            html='<script>fetch("/empty.json")</script>',
            body=rss,
            base_url="https://example.com/",
        )
    )
    assert extra == {}
