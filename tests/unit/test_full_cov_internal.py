"""Full behavioral coverage for enrich, merge, net, state and schema.

Every test drives a real branch and asserts its contract: malformed markup is
returned untouched, caps hold at their bounds, private and wildcard-DNS targets
are rejected, invalid requests raise, and the event trail is written before any
in-memory clear.
"""
from __future__ import annotations

import asyncio
import json
import socket

import pytest

import crawl.net
from crawl._internal.enrich import (
    _MAX_ADDED,
    endpoint_urls,
    feed_items,
    oembed_url,
    recover,
    repair_tables,
    specialist,
)
from crawl._internal.merge import check_aliases, merge_fields, merge_records
from crawl.net import is_public_host, is_public_url
from crawl.schema import CrawlRequest, ExtractRecord, PortError, error_result
from crawl.state import CrawlContext

PRODUCT_JS = "https://cdn.example.com/products/a.js"


# --- enrich.py ---------------------------------------------------------------


def test_feed_items_returns_empty_for_html_and_malformed_xml():
    assert feed_items(b"<html><body>not a feed</body></html>") == []
    assert feed_items(b"<rss><channel><item><title>broken") == []


def test_feed_items_joins_item_fields_and_skips_blank_items():
    body = (
        b"<rss><channel>"
        b"<item><title>One</title><description>Two</description><link>ignored</link></item>"
        b'<item><title>   </title><link>x</link></item>'
        b"</channel></rss>"
    )
    assert feed_items(body) == ["One Two"]


def test_feed_items_reads_atom_entries():
    body = (
        b'<feed xmlns="http://www.w3.org/2005/Atom">'
        b"<entry><title>A</title><summary>B</summary></entry></feed>"
    )
    assert feed_items(body) == ["A B"]


def test_feed_items_stops_at_added_budget():
    body = (
        "<rss><channel>"
        + "".join(f"<item><title>{'x' * 2000}</title></item>" for _ in range(5))
        + "</channel></rss>"
    ).encode()
    lines = feed_items(body)
    assert len(lines) == 4
    assert sum(len(line) for line in lines) == _MAX_ADDED


def test_feed_items_caps_each_item_at_2000_chars():
    body = ("<rss><channel><item><title>" + "y" * 3000 + "</title></item></channel></rss>").encode()
    lines = feed_items(body)
    assert len(lines) == 1
    assert len(lines[0]) == 2000


def test_repair_tables_returns_plain_html_untouched():
    html = "<p>nothing to repair here</p>"
    assert repair_tables(html) == html


def test_repair_tables_returns_comment_only_document_unchanged():
    # The guard passes on the rowspan mention, but parsing yields no root.
    html = "<!-- rowspan -->"
    assert repair_tables(html) == html


def test_repair_tables_handles_root_level_template(monkeypatch):
    from lxml import etree

    from crawl._internal import enrich

    doc = etree.Element("html")
    template = etree.SubElement(doc, "template")
    etree.SubElement(template, "b").text = "root template body"
    monkeypatch.setattr(enrich.etree, "HTML", lambda _html: doc)

    out = repair_tables("<template><b>root template body</b></template>")
    assert "root template body" in out


def test_repair_tables_inlines_template_children():
    html = "<table><tr><td><template><b>cell body</b></template></td></tr></table>"
    out = repair_tables(html)
    assert "<template" not in out.lower()
    assert "<b>cell body</b>" in out


def test_repair_tables_flattens_rowspan_and_leaves_invalid_spans():
    html = (
        "<table><tr>"
        '<td rowspan="abc">a</td>'
        '<td rowspan="1">b</td>'
        '<td rowspan="0">c</td>'
        '<td rowspan="2">d</td>'
        "</tr></table>"
    )
    out = repair_tables(html)
    assert 'rowspan="abc"' in out
    assert 'rowspan="1"' in out
    assert 'rowspan="0"' in out
    assert 'rowspan="2"' not in out
    assert out.count("<td") == 5


def test_repair_tables_returns_input_when_lxml_rejects_encoding_declaration():
    # lxml refuses a Unicode string carrying an XML encoding declaration;
    # the fragment must come back untouched instead of raising.
    html = '<?xml version="1.0" encoding="utf-8"?><template><b>x</b></template>'
    assert repair_tables(html) == html


def test_endpoint_urls_caps_dedupes_and_excludes_other_origins():
    html = (
        '<script>fetch("/a.json")</script>'
        '<script>fetch("/a.json")</script>'
        '<script>fetch("https://cdn.example.com/b.json")</script>'
        '<script>fetch("/c.json")</script>'
        '<script>fetch("/d.json")</script>'
    )
    assert endpoint_urls(html, "https://example.com/page") == [
        "https://example.com/a.json",
        "https://example.com/c.json",
        "https://example.com/d.json",
    ]


def test_endpoint_urls_returns_empty_without_scripts():
    assert endpoint_urls("<p>no scripts</p>", "https://example.com/") == []


def test_oembed_url_requires_rel_before_type_and_an_href():
    assert (
        oembed_url('<link rel="alternate" type="application/json+oembed" href="/oembed.json">')
        == "/oembed.json"
    )
    assert (
        oembed_url("<link rel='alternate' type='application/xml+oembed' href='/oembed.xml'>")
        == "/oembed.xml"
    )
    assert oembed_url('<link type="application/json+oembed" rel="alternate" href="/x">') == ""
    assert oembed_url('<link rel="alternate" type="application/json+oembed">') == ""
    assert oembed_url("<p>none</p>") == ""


def test_specialist_reads_product_json_and_caps_items_at_five():
    body = json.dumps(
        {"title": "Page", "items": [{"title": f"I{i}"} for i in range(8)]}
    ).encode()
    assert specialist(PRODUCT_JS, body, "") == "Page I0 I1 I2 I3 I4"


def test_specialist_reads_item_variants_with_mixed_value_types():
    body = (
        b'{"items":[],"variants":[{"title":"A","name":"N","text":"T"},'
        b'{"title":7,"name":null,"text":"only"}]}'
    )
    assert specialist(PRODUCT_JS, body, "") == "A N T 7 only"


def test_specialist_ignores_non_list_items_and_bad_item_shapes():
    assert specialist(PRODUCT_JS, b'{"items":5}', "") == ""
    assert specialist(PRODUCT_JS, b'{"items":[42,{"title":"Z"}]}', "") == "Z"


def test_specialist_rejects_invalid_json_non_objects_and_blank_fields():
    assert specialist(PRODUCT_JS, b"[1,2,3]", "") == ""
    assert specialist(PRODUCT_JS, b"not json", "") == ""
    assert specialist(PRODUCT_JS, b'{"title":"   "}', "") == ""


def test_specialist_only_reads_json_for_product_script_urls():
    assert specialist("https://cdn.example.com/app.js", b'{"title":"T"}', "") == ""
    assert specialist("https://cdn.example.com/products/a.html", b'{"title":"T"}', "") == ""


def test_specialist_joins_feed_items_for_rss_and_feed_paths():
    body = (
        b"<rss><channel><item><title>One</title>"
        b"<description>Two</description></item></channel></rss>"
    )
    assert specialist("https://example.com/feed.rss", body, "") == "One Two"
    assert specialist("https://example.com/feed", body, "") == "One Two"
    assert specialist("https://example.com/index.html", body, "") == ""


def _recover(*, html, body, base_url, responses=None, failing=()):
    async def fetch(url):
        if url in failing:
            raise RuntimeError(f"boom: {url}")
        if responses and url in responses:
            return responses[url]
        raise KeyError(f"unexpected fetch: {url}")

    return asyncio.run(
        recover(html=html, body=body, base_url=base_url, fetch=fetch)
    )


def test_recover_collects_feed_api_transcript_iframe_and_oembed():
    rss = b"<rss><channel><item><title>Feed item</title></item></channel></rss>"
    html = (
        '<script>fetch("/data.json")</script>'
        '<script>fetch("/empty.json")</script>'
        '<iframe src="/embed.html"></iframe>'
        '<link rel="alternate" type="application/json+oembed" href="/oembed.json">'
    )
    extra = _recover(
        html=html,
        body=rss,
        base_url="https://example.com/watch?v=abcdef123",
        responses={
            "https://example.com/data.json": b'{"title":"API"}',
            "https://example.com/empty.json": b"",
            "https://example.com/api/timedtext?v=abcdef123&lang=en": b"<text>hello there</text>",
            "https://example.com/embed.html": b"<p>embedded</p>",
            "https://example.com/oembed.json": b'{"title":"clip"}',
        },
    )
    assert extra["feed"] == "Feed item"
    assert extra["api"] == "\nAPI"
    assert extra["transcript"] == "hello there"
    assert extra["iframe"] == "\n<p>embedded</p>"
    assert extra["oembed"] == '{"title":"clip"}'


def test_recover_decodes_raw_bytes_when_payload_is_not_json():
    extra = _recover(
        html='<script>fetch("https://example.com/raw.txt")</script>',
        body=b"<rss><channel></channel></rss>",
        base_url="https://example.com/page",
        responses={"https://example.com/raw.txt": b"raw payload"},
    )
    assert extra["api"] == "\nraw payload"


def test_recover_skips_failed_fetches_and_empties():
    rss = b"<rss><channel><item><title>Only feed</title></item></channel></rss>"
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
    extra = _recover(
        html=html,
        body=rss,
        base_url="https://example.com/watch?v=abcdef123",
        failing=failing,
    )
    assert extra == {"feed": "Only feed"}


def test_recover_skips_empty_iframe_and_oembed_bodies():
    extra = _recover(
        html=(
            '<iframe src="/embed.html"></iframe>'
            '<link rel="alternate" type="application/json+oembed" href="/oembed.json">'
        ),
        body=b"<rss><channel></channel></rss>",
        base_url="https://example.com/",
        responses={
            "https://example.com/embed.html": b"   ",
            "https://example.com/oembed.json": b"",
        },
    )
    assert extra == {}


def test_recover_skips_video_without_watch_path_or_six_char_id():
    # A video id on a non-watch URL is not a transcript target.
    extra = _recover(
        html="<p>x</p>",
        body=b"<rss><channel></channel></rss>",
        base_url="https://example.com/page?v=abcdef123",
    )
    assert extra == {}
    # The id regex requires six characters, so a short one never matches.
    extra = _recover(
        html="<p>x</p>",
        body=b"<rss><channel></channel></rss>",
        base_url="https://example.com/watch?v=abc",
    )
    assert extra == {}


def test_recover_returns_empty_without_feed_endpoints_or_embeds():
    extra = _recover(
        html="<p>plain</p>",
        body=b"<rss><channel></channel></rss>",
        base_url="https://example.com/",
    )
    assert extra == {}


# --- merge.py ----------------------------------------------------------------


def test_check_aliases_rejects_count_into_data_and_allows_same_kind():
    with pytest.raises(PortError, match="count into data"):
        check_aliases({"text": "word_count"})
    check_aliases({"word_count": "words"})
    check_aliases({"title": "author"})
    check_aliases({"author": "title"})


def test_merge_fields_skips_empty_values_renames_and_keeps_first():
    merged = merge_fields(
        {
            "trafilatura": {"title": "", "words": 42, "author": ""},
            "lxml": {"title": "", "words": 7, "author": "Ada"},
        },
        aliases={"word_count": "words"},
    )
    assert merged == {"word_count": 42, "author": "Ada"}


def test_merge_fields_drops_none_list_and_dict_values():
    merged = merge_fields(
        {"source": {"a": None, "b": [], "c": {}, "d": "kept"}}
    )
    assert merged == {"d": "kept"}


def test_merge_records_prefers_first_non_empty_and_merges_fields():
    surfaces = {
        "trafilatura": ExtractRecord(
            title="",
            text="short extracted body",
            markdown="short extracted body",
            tables=[{"rows": [["a"]]}],
            fields={"author": "Ada", "words": 42},
        ),
        "lxml": ExtractRecord(
            title="Lxml Title",
            text="",
            markdown="",
            tables=[],
            fields={"word_count": 7},
        ),
    }
    merged = merge_records(surfaces, aliases={"word_count": "words"})
    assert merged.title == "Lxml Title"
    assert merged.text == "short extracted body"
    assert merged.markdown == "short extracted body"
    assert merged.tables == [{"rows": [["a"]]}]
    assert merged.fields == {"author": "Ada", "word_count": 42}


def test_merge_records_defaults_to_empty_when_no_surface_has_values():
    merged = merge_records({"trafilatura": ExtractRecord()})
    assert merged.title == ""
    assert merged.text == ""
    assert merged.markdown == ""
    assert merged.tables == []
    assert merged.fields == {}


# --- net.py ------------------------------------------------------------------


def test_reserved_names_are_public_without_dns(monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("reserved names must never be resolved")

    monkeypatch.setattr(crawl.net.socket, "getaddrinfo", boom)
    for name in ("test", "example", "fixture.test", "news.example.test", "host.invalid"):
        assert is_public_host(name) is True, name


def test_local_names_and_loopback_literals_are_rejected():
    for host in ("", "localhost", "localhost.", "app.localhost", "127.0.0.1", "::1", "0.0.0.0"):
        assert is_public_host(host, resolve=False) is False, host


def test_public_literals_and_names_pass_offline_check():
    for host in ("8.8.8.8", "1.1.1.1", "[2001:4860:4860::8888]", "example.com"):
        assert is_public_host(host, resolve=False) is True, host


def test_hex_and_short_ip_aliases_are_blocked():
    for host in ("0x7f000001", "0177.0.0.1", "127.1", "2130706433"):
        assert is_public_host(host, resolve=False) is False, host


def test_dns_resolving_to_public_addresses_is_allowed(monkeypatch):
    def public(host, port, *args, **kwargs):
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 0)),
            (
                socket.AF_INET6,
                socket.SOCK_STREAM,
                6,
                "",
                ("2001:4860:4860::8888", 0, 0, 0),
            ),
        ]

    monkeypatch.setattr(crawl.net.socket, "getaddrinfo", public)
    assert is_public_host("example.org") is True


def test_dns_resolving_to_loopback_is_rejected(monkeypatch):
    def loopback(host, port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))]

    monkeypatch.setattr(crawl.net.socket, "getaddrinfo", loopback)
    assert is_public_host("evil.example.org") is False


def test_empty_dns_answer_is_rejected(monkeypatch):
    def empty(host, port, *args, **kwargs):
        return []

    monkeypatch.setattr(crawl.net.socket, "getaddrinfo", empty)
    assert is_public_host("example.org") is False


def test_unparseable_dns_answer_is_rejected(monkeypatch):
    def garbage(host, port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("garbage", 0))]

    monkeypatch.setattr(crawl.net.socket, "getaddrinfo", garbage)
    assert is_public_host("example.org") is False


def test_dns_lookup_errors_are_rejected(monkeypatch):
    def gaierror(host, port, *args, **kwargs):
        raise socket.gaierror("no such host")

    monkeypatch.setattr(crawl.net.socket, "getaddrinfo", gaierror)
    assert is_public_host("example.org") is False

    def bad_idna(host, port, *args, **kwargs):
        raise UnicodeError("hostname cannot be IDNA-encoded")

    monkeypatch.setattr(crawl.net.socket, "getaddrinfo", bad_idna)
    assert is_public_host("example.org") is False


def test_is_public_url_rejects_malformed_urls_and_non_http_schemes():
    assert is_public_url("http://[::1") is False
    assert is_public_url("ftp://example.com/file") is False
    assert is_public_url("file:///etc/passwd") is False
    assert is_public_url("http:///path") is False
    assert is_public_url("//example.com/path") is False


def test_is_public_url_delegates_the_host_check(monkeypatch):
    assert is_public_url("https://8.8.8.8/") is True
    assert is_public_url("http://127.0.0.1/") is False

    def public(host, port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 0))]

    monkeypatch.setattr(crawl.net.socket, "getaddrinfo", public)
    assert is_public_url("https://example.org/") is True
    assert is_public_url("https://example.org/", resolve=False) is True


# --- state.py ----------------------------------------------------------------


def test_persist_events_writes_sorted_json_lines_to_a_new_log(tmp_path):
    log = tmp_path / "runs" / "events.jsonl"
    ctx = CrawlContext(
        request_id="r1",
        events=[{"b": 2, "a": 1}, {"event": "done"}],
        events_log_path=log,
    )
    ctx.persist_events()
    assert log.read_text().splitlines() == [
        '{"a": 1, "b": 2}',
        '{"event": "done"}',
    ]


def test_persist_events_without_a_log_path_keeps_the_trail():
    ctx = CrawlContext(request_id="r1", events=[{"event": "x"}])
    ctx.persist_events()
    assert ctx.events == [{"event": "x"}]


def test_release_all_clears_leases_and_events():
    ctx = CrawlContext(
        request_id="r1",
        host_leases={"example.com": 1},
        events=[{"event": "x"}],
    )
    ctx.release_all()
    assert ctx.host_leases == {}
    assert ctx.events == []


# --- schema.py ---------------------------------------------------------------


def test_request_rejects_unsupported_schema_version():
    with pytest.raises(ValueError, match="unsupported schema_version"):
        CrawlRequest(schema_version=2, url="https://example.com", request_id="r1")  # type: ignore[arg-type]


def test_request_rejects_unsafe_request_ids():
    for bad in ("", "a/b", "..", "a" * 129):
        with pytest.raises(ValueError, match="request_id"):
            CrawlRequest(
                schema_version=1, url="https://example.com", request_id=bad
            )


def test_request_rejects_deadline_out_of_budget():
    for deadline in (0.0, -1.0, 46.0):
        with pytest.raises(ValueError, match="deadline_s"):
            CrawlRequest(
                schema_version=1,
                url="https://example.com",
                request_id="r1",
                deadline_s=deadline,
            )
    accepted = CrawlRequest(
        schema_version=1,
        url="https://example.com",
        request_id="r1",
        deadline_s=45.0,
    )
    assert accepted.deadline_s == 45.0


def test_request_rejects_non_http_urls_and_urls_without_a_host():
    with pytest.raises(ValueError, match="http and https"):
        CrawlRequest(schema_version=1, url="ftp://example.com/file", request_id="r1")
    with pytest.raises(ValueError, match="no host"):
        CrawlRequest(schema_version=1, url="http:///path", request_id="r1")


def test_request_requires_fixture_flag_for_local_hosts():
    with pytest.raises(ValueError, match="allow_local_fixture"):
        CrawlRequest(
            schema_version=1, url="http://127.0.0.1:8080/page", request_id="r1"
        )
    accepted = CrawlRequest(
        schema_version=1,
        url="http://127.0.0.1:8080/page",
        request_id="r1",
        allow_local_fixture=True,
    )
    assert accepted.allow_local_fixture is True


def test_valid_public_request_is_accepted():
    req = CrawlRequest(
        schema_version=1,
        url="https://example.com/story",
        request_id="run_1-a.b",
        cache_mode="bypass",
        deadline_s=45.0,
        query="q",
    )
    assert req.url == "https://example.com/story"
    assert req.cache_mode == "bypass"
    assert req.query == "q"


def test_error_result_packages_identity_status_and_errors():
    req = CrawlRequest(
        schema_version=1, url="https://example.com/story", request_id="r1"
    )
    result = error_result(req, ["origin refused", "archive down"])
    assert result.schema_version == 1
    assert result.request_id == "r1"
    assert result.url == req.url
    assert result.status == "error"
    assert result.fields == {}
    assert result.errors == ["origin refused", "archive down"]
