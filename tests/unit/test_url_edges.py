"""Edge branches of crawl._internal.url: malformed input, caps, RFC paths."""

import pytest

from crawl._internal.url import _remove_dot_segments, dedupe, normalize


def test_invalid_percent_hex_is_kept_verbatim():
    # %zz is not hex: the percent sign survives and parsing continues.
    assert normalize("https://example.com/%zz/a") == "https://example.com/%zz/a"
    # Trailing incomplete escape has no three characters to inspect.
    assert normalize("https://example.com/x%2") == "https://example.com/x%2"
    assert normalize("https://example.com/x%") == "https://example.com/x%"


def test_percent_escape_normalization_in_query():
    assert normalize("https://example.com/p?a=%61&b=%2f") == (
        "https://example.com/p?a=a&b=%2F"
    )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("../a/b", "a/b"),
        ("./a/b", "a/b"),
        ("/./a", "/a"),
        ("/.", "/"),
        ("/..", "/"),
        ("/../a", "/a"),
        ("/a/../b", "/b"),
        ("/a/..", "/"),
        (".", ""),
        ("..", ""),
        ("a/b", "a/b"),
    ],
)
def test_remove_dot_segments_covers_every_rfc_case(raw, expected):
    assert _remove_dot_segments(raw) == expected


def test_normalize_rejects_non_string_input():
    assert normalize(None) == ""
    assert normalize(42) == ""
    assert normalize(b"https://example.com/") == ""


@pytest.mark.parametrize("url", ["https://example.com:nope/", "https://example.com:99999/"])
def test_normalize_rejects_invalid_port(url):
    # .port raises ValueError for a non-numeric or out-of-range port.
    assert normalize(url) == ""


def test_normalize_default_and_explicit_ports():
    assert normalize("https://example.com:443/x") == "https://example.com/x"
    assert normalize("http://example.com:80/x") == "http://example.com/x"
    assert normalize("http://example.com:8080/x") == "http://example.com:8080/x"


def test_normalize_ipv6_literal_brackets_and_lowercases_host():
    assert normalize("HTTPS://[2001:DB8::1]:443/x#frag") == "https://[2001:db8::1]/x"
    assert normalize("http://[::1]:443/a") == "http://[::1]:443/a"
    assert normalize("http://[::1]:8080/a") == "http://[::1]:8080/a"


def test_dedupe_limit_stops_before_later_urls():
    urls = ["https://a.com/1", "https://a.com/1", "https://b.com/2", "https://c.com/3"]
    assert dedupe(urls, limit=2) == ["https://a.com/1", "https://b.com/2"]
    assert dedupe(urls, limit=0) == []


def test_dedupe_skips_unnormalizable_and_non_string_entries():
    assert dedupe([None, "ftp://example.com/x", "https://a.com/"]) == ["https://a.com/"]
