"""Context-anchored JS endpoint mining (the jsluice matcher-registry idea)."""

from crawl._internal.jsendpoints import endpoint_urls

PAGE_URL = "https://app.example.test/dashboard"


def _page(*scripts):
    inner = "".join(f"<script>{s}</script>" for s in scripts)
    return f"<html><head>{inner}</head><body></body></html>"


def test_fetch_call_mined_and_resolved():
    got = endpoint_urls(_page('fetch("/api/status").then(r => r.json())'), PAGE_URL)
    assert got == ["https://app.example.test/api/status"]


def test_matcher_precision_order():
    page = _page(
        'axios.get("/v1/users").then(save)',
        'let x = new XMLHttpRequest(); x.open("GET", "/v1/me", true)',
        'location.assign("/logout")',
        'document.querySelector("img").src = "/ping.png"',
    )
    got = endpoint_urls(page, PAGE_URL)
    assert "https://app.example.test/v1/users" in got
    assert "https://app.example.test/v1/me" in got
    assert "https://app.example.test/logout" in got
    assert "https://app.example.test/ping.png" in got


def test_bare_literal_not_mined():
    page = _page('const banner = "https://cdn.example.test/banner.png"')
    assert endpoint_urls(page, PAGE_URL) == []


def test_template_literal_skipped_not_guessed():
    page = _page("fetch(`/api/users/${id}`).then(save)")
    assert endpoint_urls(page, PAGE_URL) == []


def test_data_and_anchor_schemes_skipped():
    page = _page(
        'location.href = "javascript:void(0)"',
        'el.href = "#section"',
        'img.src = "data:image/png;base64,AA"',
    )
    assert endpoint_urls(page, PAGE_URL) == []


def test_relative_resolves_against_page():
    page = _page('fetch("../api/up")')
    assert endpoint_urls(page, PAGE_URL) == ["https://app.example.test/api/up"]


def test_dedup_and_cap():
    body = "".join(f'fetch("/api/r{i}");' for i in range(30))
    got = endpoint_urls(_page(body), PAGE_URL, limit=5)
    assert len(got) == 5


def test_no_scripts_returns_empty():
    assert endpoint_urls("<html><body><p>text</p></body></html>", PAGE_URL) == []


def test_non_http_base_returns_empty():
    assert endpoint_urls(_page('fetch("/x")'), "file:///tmp/p.html") == []
