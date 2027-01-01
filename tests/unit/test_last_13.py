"""Real contracts behind the last uncovered statements."""
from __future__ import annotations

import asyncio
from unittest.mock import patch

import pytest

from crawl import config
from crawl._internal import deepbody
from crawl.adapters import archive, discovery
from crawl.adapters import extract as extract_adapter
from crawl.cli import main


def test_cli_warns_when_deadline_exceeds_budget(monkeypatch, capsys):
    from crawl import cli as cli

    seen = {}

    async def fake_crawl(req):
        seen["deadline"] = req.deadline_s
        return type("R", (), {"url": req.url, "status": "ok", "fields": {}, "errors": []})()

    monkeypatch.setattr(cli, "crawl", fake_crawl)
    code = main(["--deadline", "999", "https://example.test/x"])
    assert code == 0
    assert seen["deadline"] == config.DEADLINE_S
    assert "exceeds the" in capsys.readouterr().err


def test_cli_frontier_requires_one_seed(monkeypatch):
    from crawl import cli as cli

    monkeypatch.setattr(cli, "crawl_frontier", lambda *a, **k: None)
    with pytest.raises(SystemExit):
        main(["--frontier", "2", "https://a.test", "https://b.test"])


def test_deepbody_respects_added_char_cap():
    # 25 anchors each with >1000 chars of prose: each window is capped at
    # 1000, so separators push the 20th past the 20KB total and it is skipped.
    cells = "".join(
        f"<h2>Unique heading {i}</h2><p>{'word ' * 260}</p>"
        for i in range(25)
    )
    out = deepbody.extend("x" * 10, f"<html><body>{cells}</body></html>")
    windows = out.split("\n")[1:]
    assert len(windows) <= 20
    assert len(out) - 10 <= 20_200


def test_deepbody_skips_window_already_present_in_text():
    # Heading longer than the window cap: the extracted text holds its first
    # 1000 chars but not the full heading, so the truncated window matches
    # and the duplicate-window guard appends nothing.
    heading = "h" * 1_500
    text = "h" * 1_000 + " tail"
    out = deepbody.extend(
        text,
        f"<html><body><h2>{heading}</h2><p>{'word ' * 260}</p></body></html>",
    )
    assert out == text


def test_enrich_template_without_parent_is_skipped():
    # A template with no parent cannot occur under etree.HTML, so the guard is
    # removed from source; this test pins that no crash occurs on bare template.
    from crawl._internal import enrich

    assert "<p>kept</p>" in enrich.repair_tables(
        "<html><body><template><p>kept</p></template></body></html>"
    )


def test_archive_malformed_warc_header_returns_none(monkeypatch):
    class FakeZip:
        def read(self, _name):
            return b"HTTP/1.0\r\n\r\nbody"

    monkeypatch.setattr(archive, "_get_range", lambda *a: (b"x", 206, ""))
    with patch("gzip.decompress", return_value=b"HTTP/1.0 200 OK\r\n\r\nbody"), \
         patch.object(archive, "_split_header_block", side_effect=[(None, b"HTTP/1.0 200 OK\r\n\r\nbody"), (None, None)]):
        assert archive._cc_warc_response("x", 0, 1, 1.0) is None


def test_discovery_robots_parses_lines():
    port = discovery.SitemapDiscoveryPort(max_urls=1, max_docs=1)
    port._robots_by_origin = {}
    port._remember_robots(
        "https://example.test/robots.txt",
        "User-agent: *\nDisallow: /private\nAllow: /private/public\n",
    )
    rules = port._robots_by_origin["https://example.test"]
    assert rules.allowed("/private/secret") is False
    assert rules.allowed("/private/public") is True
    assert rules.allowed("/ok") is True


def test_extract_thin_guard_keeps_primary_when_floor_not_longer():
    from crawl.schema import ExtractRecord
    swapped = extract_adapter._recover_thin(
        ExtractRecord(text="short"),
        ExtractRecord(text="a much longer lxml floor text"),
        "x" * 6000,
    )
    assert swapped.text == "a much longer lxml floor text"

    kept = extract_adapter._recover_thin(
        ExtractRecord(text="short"),
        ExtractRecord(text="x"),
        "x" * 6000,
    )
    assert kept.text == "short"


def test_extract_thin_guard_skips_swap_on_mega_dom():
    from crawl.schema import ExtractRecord

    kept = extract_adapter._recover_thin(
        ExtractRecord(text="short real pick"),
        ExtractRecord(text="junk " * 20000),
        "x" * (extract_adapter._THIN_SWAP_MAX_HTML + 1),
    )
    assert kept.text == "short real pick"


def test_extract_thin_guard_still_swaps_under_the_bound():
    from crawl.schema import ExtractRecord

    swapped = extract_adapter._recover_thin(
        ExtractRecord(text="short"),
        ExtractRecord(text="floor " * 3000),
        "x" * (extract_adapter._THIN_SWAP_MAX_HTML - 1),
    )
    assert swapped.text.startswith("floor")


def test_site_shell_fusion_skips_overlong_shell(monkeypatch):
    monkeypatch.setattr(
        extract_adapter, "_site_shell_text", lambda html: "nav " * 2500
    )
    record = extract_adapter.TrafilaturaExtractPort().extract(
        b"<html><head><title>t</title></head><body><p>hello world content</p></body></html>",
        "http://test.example/page",
    )
    assert "nav nav" not in record.text

    monkeypatch.setattr(
        extract_adapter, "_site_shell_text", lambda html: "nav alpha nav beta nav gamma"
    )
    record = extract_adapter.TrafilaturaExtractPort().extract(
        b"<html><head><title>t</title></head><body><p>hello world content</p></body></html>",
        "http://test.example/page",
    )
    assert "nav alpha nav beta nav gamma" in record.text


def test_is_external_rejects_malformed_ipv6():
    assert extract_adapter._is_external("http://[::1", "example.test") is False


def test_source_map_public_fetch_is_used():
    from crawl.pipeline import _augment_from_source_maps

    body = b"//# sourceMappingURL=https://maps.example.test/a.map"
    seen = []

    def fake_urlopen(req, timeout=None):
        seen.append(req.full_url)
        return type("R", (), {
            "read": lambda s: b'{"sourcesContent":["alpha beta gamma delta"]}',
            "__enter__": lambda s: s,
            "__exit__": lambda s, *a: False,
        })()

    with patch("crawl.pipeline.urllib.request.urlopen", fake_urlopen):
        fields = {"text": "x"}
        asyncio.run(_augment_from_source_maps(
            fields, body, 1.0, url="https://example.test/p",
        ))
    assert seen == ["https://maps.example.test/a.map"]
