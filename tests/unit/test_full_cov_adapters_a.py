"""Behavioral tests for the archive, discovery, http and markdown adapters.

Every external call is a test double, so the coverage report for this file is
self-contained: running it alone exercises the real control flow of all four
modules, including the error contracts each one advertises.
"""

from __future__ import annotations

import asyncio
import contextlib
import gzip
import json
import urllib.request
import zlib
from types import SimpleNamespace
from urllib.error import HTTPError, URLError

import pytest
import trafilatura
from aiolimiter import AsyncLimiter

from crawl.adapters import archive, discovery, markdown
from crawl.adapters import http as http_mod
from crawl.ports import FetchRecord, PortError

_URL = "https://example.test/story"
_AVAIL = json.dumps(
    {
        "archived_snapshots": {
            "closest": {
                "available": True,
                "timestamp": "20240101120000",
                "url": f"https://web.archive.org/web/20240101120000/{_URL}",
            }
        }
    }
).encode()
_SNAPSHOT = b"<html><body><p>archived content captured by a public snapshot.</p></body></html>"


class _FakeUrlResponse:
    """urlopen-shaped response; read() is repeatable because fakes never rewind."""

    def __init__(self, body=b"", status=200, url="", headers=None):
        self.body = body
        self.status = status
        self.url = url
        self.headers = headers or {}

    def read(self, size=-1):
        return self.body if size < 0 else self.body[:size]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


# --- archive.py ---------------------------------------------------------------


def test_get_returns_body_status_and_final_url(monkeypatch):
    seen = {}

    def fake(req, timeout=None):
        seen["url"] = req.full_url
        seen["timeout"] = timeout
        return _FakeUrlResponse(b"payload", status=200, url="https://final.example/")

    monkeypatch.setattr(urllib.request, "urlopen", fake)
    assert archive._get("https://archive.org/x", 5) == (
        b"payload",
        200,
        "https://final.example/",
    )
    assert seen == {"url": "https://archive.org/x", "timeout": 5}


def test_closest_timestamp_comes_from_the_availability_api(monkeypatch):
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=None: _FakeUrlResponse(_AVAIL))
    assert archive._closest_ts(_URL, 5) == "20240101120000"


def test_closest_timestamp_recovers_from_the_snapshot_url(monkeypatch):
    avail = json.dumps(
        {
            "archived_snapshots": {
                "closest": {
                    "available": True,
                    "url": "https://web.archive.org/web/20231201000000/https://x.test/",
                }
            }
        }
    ).encode()
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=None: _FakeUrlResponse(avail))
    assert archive._closest_ts("https://x.test/", 5) == "20231201000000"


@pytest.mark.parametrize(
    "reply",
    [
        URLError("archive.org down"),
        _FakeUrlResponse(b"gone", status=500),
        _FakeUrlResponse(b"not json"),
        _FakeUrlResponse(json.dumps({"archived_snapshots": {}}).encode()),
        _FakeUrlResponse(json.dumps({"archived_snapshots": {"closest": {"available": False}}}).encode()),
        _FakeUrlResponse(
            json.dumps(
                {"archived_snapshots": {"closest": {"available": True, "timestamp": "soon", "url": "no match"}}}
            ).encode()
        ),
    ],
    ids=["unreachable", "http-error", "bad-json", "no-closest", "unavailable", "unusable-timestamp"],
)
def test_closest_timestamp_never_invents_a_snapshot(monkeypatch, reply):
    def fake(req, timeout=None):
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(urllib.request, "urlopen", fake)
    assert archive._closest_ts(_URL, 5) == ""


def test_wayback_fetch_returns_the_closest_snapshot(monkeypatch):
    def fake(req, timeout=None):
        if "wayback/available" in req.full_url:
            return _FakeUrlResponse(_AVAIL, url=req.full_url)
        return _FakeUrlResponse(_SNAPSHOT, url=f"https://web.archive.org/web/20240101120000/{_URL}")

    monkeypatch.setattr(urllib.request, "urlopen", fake)
    record, timestamp = asyncio.run(archive.wayback_fetch(_URL))

    assert record.url == _URL
    assert record.status == 200
    assert record.body == _SNAPSHOT
    assert timestamp == "20240101120000"


@pytest.mark.parametrize("url", ["http://127.0.0.1/x", "https://archive.org/x"])
def test_wayback_refuses_targets_the_origin_would_receive(url):
    with pytest.raises(PortError, match="not recoverable"):
        asyncio.run(archive.wayback_fetch(url))


def test_wayback_without_a_snapshot_is_typed(monkeypatch):
    empty = json.dumps({"archived_snapshots": {}}).encode()
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=None: _FakeUrlResponse(empty))
    with pytest.raises(PortError, match="wayback: no snapshot"):
        asyncio.run(archive.wayback_fetch(_URL))


def test_wayback_snapshot_transport_failure_is_typed(monkeypatch):
    def fake(req, timeout=None):
        if "wayback/available" in req.full_url:
            return _FakeUrlResponse(_AVAIL, url=req.full_url)
        raise OSError("snapshot host down")

    monkeypatch.setattr(urllib.request, "urlopen", fake)
    with pytest.raises(PortError, match="wayback: snapshot host down"):
        asyncio.run(archive.wayback_fetch(_URL))


@pytest.mark.parametrize(
    ("body", "status"),
    [(b"", 200), (_SNAPSHOT, 404)],
    ids=["empty-body", "http-error"],
)
def test_wayback_unusable_snapshot_is_typed(monkeypatch, body, status):
    def fake(req, timeout=None):
        if "wayback/available" in req.full_url:
            return _FakeUrlResponse(_AVAIL, url=req.full_url)
        return _FakeUrlResponse(body, status=status)

    monkeypatch.setattr(urllib.request, "urlopen", fake)
    with pytest.raises(PortError, match="wayback: snapshot HTTP"):
        asyncio.run(archive.wayback_fetch(_URL))


def test_get_range_sends_the_window_and_lowercases_headers(monkeypatch):
    seen = {}

    def fake(req, timeout=None):
        seen["range"] = req.get_header("Range")
        return _FakeUrlResponse(b"window", status=206, headers={"Content-Range": "bytes 0-5/100"})

    monkeypatch.setattr(urllib.request, "urlopen", fake)
    assert archive._get_range("https://data.commoncrawl.org/x", "bytes=0-5", 5) == (
        b"window",
        206,
        {"content-range": "bytes 0-5/100"},
    )
    assert seen["range"] == "bytes=0-5"


def test_memgator_refuses_a_local_target():
    with pytest.raises(PortError, match="local target not recoverable"):
        asyncio.run(archive.memgator_fetch("http://127.0.0.1/page"))


def test_memgator_timemap_transport_failure_is_typed(monkeypatch):
    def boom(url, timeout):
        raise OSError("memgator host down")

    monkeypatch.setattr(archive, "_get", boom)
    with pytest.raises(PortError, match="memgator: memgator host down"):
        asyncio.run(archive.memgator_fetch(_URL))


def test_memgator_http_error_is_typed(monkeypatch):
    monkeypatch.setattr(archive, "_get", lambda url, timeout: (b"", 503, url))
    with pytest.raises(PortError, match="memgator: timemap HTTP 503"):
        asyncio.run(archive.memgator_fetch(_URL))


@pytest.mark.parametrize("payload", [b"not json", b"{}", b'{"mementos": {}}'])
def test_memgator_malformed_timemap_is_typed(monkeypatch, payload):
    monkeypatch.setattr(archive, "_get", lambda url, timeout: (payload, 200, url))
    with pytest.raises(PortError, match="memgator: malformed timemap"):
        asyncio.run(archive.memgator_fetch(_URL))


def _timemap(mementos: list[dict]) -> bytes:
    return json.dumps({"mementos": {"list": mementos}}).encode()


def test_memgator_never_fetches_a_memento_without_a_host(monkeypatch):
    fetched: list[str] = []

    def fake_get(url, timeout):
        if url.startswith(archive._MEMGATOR):
            return (
                _timemap(
                    [
                        {"uri": "not-a-url", "datetime": "bad"},
                        {"uri": _URL, "datetime": "20200101000000"},
                    ]
                ),
                200,
                url,
            )
        fetched.append(url)
        return b"archived story", 200, url

    monkeypatch.setattr(archive, "_get", fake_get)
    record, timestamp = asyncio.run(archive.memgator_fetch(_URL))

    assert fetched == [_URL]
    assert record.body == b"archived story"
    assert timestamp == "20200101000000"


def test_memgator_reports_when_no_memento_is_fetchable(monkeypatch):
    def fake_get(url, timeout):
        if url.startswith(archive._MEMGATOR):
            return _timemap([{"uri": _URL, "datetime": "20200101000000"}]), 200, url
        raise OSError("connection refused")

    monkeypatch.setattr(archive, "_get", fake_get)
    with pytest.raises(PortError, match="memgator: no usable memento"):
        asyncio.run(archive.memgator_fetch(_URL))


@pytest.mark.parametrize("url", ["http://127.0.0.1/x", "https://archive.ph/x"])
def test_archive_today_refuses_local_and_archive_hosts(url):
    with pytest.raises(PortError, match="not recoverable"):
        asyncio.run(archive.archive_today_fetch(url))


def test_archive_today_rotates_past_a_failed_host(monkeypatch):
    attempts = []

    def fake(req, timeout=None):
        attempts.append(req.full_url)
        if req.full_url.startswith("https://archive.ph/"):
            raise OSError("host refuses this egress")
        return _FakeUrlResponse(_SNAPSHOT, url=req.full_url)

    monkeypatch.setattr(urllib.request, "urlopen", fake)
    record, timestamp = asyncio.run(archive.archive_today_fetch(_URL))

    assert record.body == _SNAPSHOT
    assert record.final_url.startswith("https://archive.md/newest/")
    assert timestamp == ""  # /newest/ exposes no trustworthy timestamp
    assert len(attempts) == 2


def test_archive_today_without_a_replay_is_typed(monkeypatch):
    monkeypatch.setattr(
        urllib.request, "urlopen", lambda req, timeout=None: _FakeUrlResponse(b"", status=404)
    )
    with pytest.raises(PortError, match="archive.today: no snapshot"):
        asyncio.run(archive.archive_today_fetch(_URL))


def test_cc_crawls_returns_newest_indexes_up_to_the_cap(monkeypatch):
    payload = json.dumps(
        [
            {"id": "CC-MAIN-2024-10"},
            {"id": "CC-MAIN-2024-05"},
            {"id": "CC-MAIN-2023-50"},
            {"id": "CC-MAIN-2023-40"},
            {"id": "CC-MAIN-2023-30"},
            {},
            "junk",
        ]
    ).encode()
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=None: _FakeUrlResponse(payload))
    assert archive._cc_crawls() == [
        "CC-MAIN-2024-10",
        "CC-MAIN-2024-05",
        "CC-MAIN-2023-50",
        "CC-MAIN-2023-40",
    ]


@pytest.mark.parametrize(
    "reply",
    [URLError("index host down"), _FakeUrlResponse(b"", status=500), _FakeUrlResponse(b"not json")],
    ids=["unreachable", "http-error", "bad-json"],
)
def test_cc_crawls_never_returns_a_bogus_index_list(monkeypatch, reply):
    def fake(req, timeout=None):
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(urllib.request, "urlopen", fake)
    assert archive._cc_crawls() == []


def test_cc_urlkey_is_a_surt_with_www_removed():
    assert archive._cc_urlkey("https://www.Example.COM/A/?b=1") == "com,example)/a"


def test_cc_url_parts_sorts_query_parameters():
    assert archive._cc_url_parts("https://www.Example.COM/A/?b=2&a=1") == (
        "example.com",
        "/a",
        "a=1&b=2",
    )
    assert archive._cc_url_parts("https://example.com/A/") == ("example.com", "/a", "")


def test_cc_url_match_distinguishes_exact_prefix_and_query():
    assert archive._cc_url_match("https://www.Example.com/a/", "http://example.com/a") is True
    assert archive._cc_url_match("https://x.test/a/b", "https://x.test/a/b/c") is True
    assert archive._cc_url_match("https://x.test/a/b", "https://x.test/a/b/c", exact=True) is False
    assert archive._cc_url_match("https://x.test/a?b=1", "https://x.test/a?b=2") is False
    assert archive._cc_url_match("https://x.test/a", "https://y.test/a") is False


def test_cc_scan_block_prefers_an_exact_capture_and_skips_junk():
    def line(
        url,
        *,
        status="200",
        mime="text/html",
        filename="f.warc.gz",
        offset=5,
        length=9,
    ):
        return b"com,example)/a 20240101120000 " + json.dumps(
            {
                "url": url,
                "status": status,
                "mime": mime,
                "filename": filename,
                "offset": offset,
                "length": length,
            }
        ).encode()

    raw = b"\n".join(
        [
            b"",
            b"not json at all",
            line("https://x.test/denied", status="403"),
            line("https://x.test/plain", mime="text/plain"),
            line("https://x.test/nofile", filename=""),
            line("https://x.test/nooffset", offset=0),
            line("https://other.test/a"),
            line("https://x.test/a/deeper"),
            line("https://x.test/a"),
        ]
    )

    capture = archive._cc_scan_block(raw, "https://x.test/a")
    assert capture is not None
    assert capture["url"] == "https://x.test/a"
    assert capture["timestamp"] == "20240101120000"
    assert capture["key"] == "com,example)/a"
    assert archive._cc_scan_block(line("https://x.test/a/deeper"), "https://x.test/a")["url"] == (
        "https://x.test/a/deeper"
    )


def test_cc_find_capture_locates_a_capture_in_the_index(monkeypatch):
    hint = archive._cc_urlkey(_URL).encode()
    cluster_line = hint + b" 0 cdxx.gz 0 20 0\n"
    cdx = gzip.compress(
        b"com,example)/story 20240101120000 "
        + json.dumps(
            {
                "url": _URL,
                "status": "200",
                "mime": "text/html",
                "filename": "crawl-data/f.warc.gz",
                "offset": 5,
                "length": 9,
            }
        ).encode()
    )

    def fake(req, timeout=None):
        if "cluster.idx" in req.full_url:
            if req.get_header("Range") == "bytes=0-0":
                return _FakeUrlResponse(
                    b"", status=206, headers={"Content-Range": f"bytes 0-0/{len(cluster_line)}"}
                )
            return _FakeUrlResponse(cluster_line, status=206)
        return _FakeUrlResponse(cdx, status=206)

    monkeypatch.setattr(urllib.request, "urlopen", fake)
    capture = archive._cc_find_capture("CC-MAIN-1", _URL, 5)

    assert capture is not None
    assert capture["filename"] == "crawl-data/f.warc.gz"
    assert capture["timestamp"] == "20240101120000"


def _range_reply(total=1, status=206, headers=None):
    if headers is None:
        headers = {"content-range": f"bytes 0-0/{total}"}
    return (b"", status, headers)


@pytest.mark.parametrize(
    "reply",
    [
        OSError("index host down"),
        (b"", 500, {"content-range": "bytes 0-0/10"}),
        (b"", 206, {"content-range": "bytes 0-0/0"}),
        (b"", 206, {}),
    ],
    ids=["unreachable", "http-error", "empty-index", "missing-range"],
)
def test_cc_find_capture_rejects_an_unusable_index(monkeypatch, reply):
    def fake(url, header, timeout):
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(archive, "_get_range", fake)
    assert archive._cc_find_capture("CC", _URL, 5) is None


def _bisect_script(second, final=None):
    """Replay canned answers for a four-byte cluster index."""
    calls = []

    def fake(_url, header, _timeout):
        if "bytes=0-0" in header:
            return _range_reply(total=4)
        calls.append(header)
        if len(calls) == 1:
            if isinstance(second, Exception):
                raise second
            return second
        if isinstance(final, Exception):
            raise final
        return final or (b"", 206, {})

    return fake


def test_cc_find_capture_gives_up_when_a_bisect_window_fails(monkeypatch):
    monkeypatch.setattr(archive, "_get_range", _bisect_script(OSError("mid-window down")))
    assert archive._cc_find_capture("CC", _URL, 5) is None


def test_cc_find_capture_gives_up_when_a_bisect_window_is_not_partial(monkeypatch):
    monkeypatch.setattr(archive, "_get_range", _bisect_script((b"", 500, {})))
    assert archive._cc_find_capture("CC", _URL, 5) is None


def test_cc_find_capture_handles_a_window_without_a_newline(monkeypatch):
    monkeypatch.setattr(archive, "_get_range", _bisect_script((b"no-newline", 206, {})))
    assert archive._cc_find_capture("CC", _URL, 5) is None


def test_cc_find_capture_handles_a_window_with_a_blank_line(monkeypatch):
    monkeypatch.setattr(archive, "_get_range", _bisect_script((b"head\n\n", 206, {})))
    assert archive._cc_find_capture("CC", _URL, 5) is None


def test_cc_find_capture_moves_the_floor_past_a_matching_window(monkeypatch):
    hint = archive._cc_urlkey(_URL).encode()
    script = _bisect_script((b"head\n" + hint + b" low\n", 206, {}), OSError("final window down"))
    monkeypatch.setattr(archive, "_get_range", script)
    assert archive._cc_find_capture("CC", _URL, 5) is None


def test_cc_find_capture_moves_the_ceiling_past_a_later_window(monkeypatch):
    script = _bisect_script((b"head\nzzz-high\n", 206, {}))
    monkeypatch.setattr(archive, "_get_range", script)
    assert archive._cc_find_capture("CC", _URL, 5) is None


def test_cc_find_capture_rejects_an_unusable_final_window(monkeypatch):
    hint = archive._cc_urlkey(_URL).encode()
    script = _bisect_script((b"head\n" + hint + b" low\n", 206, {}), (b"", 500, {}))
    monkeypatch.setattr(archive, "_get_range", script)
    assert archive._cc_find_capture("CC", _URL, 5) is None


def test_cc_find_capture_rejects_a_window_that_starts_after_the_target(monkeypatch):
    calls = []

    def fake(url, header, timeout):
        calls.append(header)
        if len(calls) == 1:  # the one-byte total probe
            return _range_reply(total=1)
        return (b"zzz block 0 10 0 0 0\n", 206, {})

    monkeypatch.setattr(archive, "_get_range", fake)
    assert archive._cc_find_capture("CC", _URL, 5) is None


def test_cc_find_capture_walks_up_to_three_index_blocks(monkeypatch):
    hint = archive._cc_urlkey(_URL).encode()
    entry = b" ".join([hint, b"0", b"blk", b"0", b"10", b"0"]) + b"\n"
    calls = []
    cdx_calls = []

    def fake(url, header, timeout):
        calls.append(header)
        if len(calls) == 1:  # the one-byte total probe
            return _range_reply(total=1)
        if "cluster.idx" in url:
            return (entry + b"zzz 0 blk 0 10 0\n" * 2, 206, {})
        cdx_calls.append(url)
        if len(cdx_calls) == 1:
            return (b"", 500, {})
        if len(cdx_calls) == 2:
            raise OSError("cdx host down")
        return (b"", 206, {})

    monkeypatch.setattr(archive, "_get_range", fake)
    assert archive._cc_find_capture("CC", _URL, 5) is None
    assert len(cdx_calls) == 3


def test_split_header_block_finds_both_separator_forms():
    assert archive._split_header_block(b"WARC\r\n\r\nbody") == (b"WARC", b"body")
    assert archive._split_header_block(b"WARC\n\nbody") == (b"WARC", b"body")
    assert archive._split_header_block(b"no separator") is None


def _warc_record(http: bytes) -> bytes:
    return gzip.compress(b"WARC/1.0\r\nContent-Length: 0\r\n\r\n" + http)


def test_cc_warc_response_decodes_an_html_capture(monkeypatch):
    http = b"HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\n\r\n" + _SNAPSHOT
    monkeypatch.setattr(archive, "_get_range", lambda *_a: (_warc_record(http), 206, {}))
    assert archive._cc_warc_response("crawl-data/f.warc.gz", 10, 99, 5) == (
        200,
        "text/html; charset=utf-8",
        _SNAPSHOT,
    )


def test_cc_warc_response_rejects_a_full_object_response(monkeypatch):
    # A range request answered with 200 means the byte window was ignored.
    http = b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n\r\nbody"
    monkeypatch.setattr(archive, "_get_range", lambda *_a: (_warc_record(http), 200, {}))
    assert archive._cc_warc_response("f", 0, 1, 5) is None


def test_cc_warc_response_rejects_a_member_without_warc_headers(monkeypatch):
    monkeypatch.setattr(archive, "_get_range", lambda *_a: (gzip.compress(b"no header block"), 206, {}))
    assert archive._cc_warc_response("f", 0, 1, 5) is None


def test_cc_warc_response_rejects_a_truncated_http_section(monkeypatch):
    # No blank line separates the HTTP headers from the body.
    http = b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n"
    monkeypatch.setattr(archive, "_get_range", lambda *_a: (_warc_record(http), 206, {}))
    assert archive._cc_warc_response("f", 0, 1, 5) is None


def test_cc_warc_response_rejects_a_malformed_status_line(monkeypatch):
    http = b"NOTHTTP\r\nContent-Type: text/html\r\n\r\nbody"
    monkeypatch.setattr(archive, "_get_range", lambda *_a: (_warc_record(http), 206, {}))
    assert archive._cc_warc_response("f", 0, 1, 5) is None


def test_cc_warc_response_survives_a_range_failure(monkeypatch):
    def boom(*_a):
        raise OSError("data host down")

    monkeypatch.setattr(archive, "_get_range", boom)
    assert archive._cc_warc_response("f", 0, 1, 5) is None


def _encoded_warc(payload: bytes, encoding: str) -> bytes:
    head = b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n"
    if encoding:
        head += f"Content-Encoding: {encoding}\r\n".encode()
    return gzip.compress(b"WARC/1.0\r\n\r\n" + head + b"\r\n" + payload)


def test_cc_warc_response_decompresses_declared_encodings(monkeypatch):
    monkeypatch.setattr(
        archive, "_get_range", lambda *_a: (_encoded_warc(gzip.compress(_SNAPSHOT), "gzip"), 206, {})
    )
    assert archive._cc_warc_response("f", 0, 1, 5)[2] == _SNAPSHOT

    monkeypatch.setattr(
        archive, "_get_range", lambda *_a: (_encoded_warc(zlib.compress(_SNAPSHOT), "deflate"), 206, {})
    )
    assert archive._cc_warc_response("f", 0, 1, 5)[2] == _SNAPSHOT


def test_cc_warc_response_refuses_an_unknown_content_encoding(monkeypatch):
    monkeypatch.setattr(
        archive, "_get_range", lambda *_a: (_encoded_warc(_SNAPSHOT, "br"), 206, {})
    )
    assert archive._cc_warc_response("f", 0, 1, 5) is None


def test_cc_warc_response_survives_a_corrupt_declared_encoding(monkeypatch):
    monkeypatch.setattr(
        archive, "_get_range", lambda *_a: (_encoded_warc(b"not gzip", "gzip"), 206, {})
    )
    assert archive._cc_warc_response("f", 0, 1, 5) is None


def test_commoncrawl_fetch_replays_a_captured_page(monkeypatch):
    monkeypatch.setattr(archive, "_cc_crawls", lambda: ["CC-MAIN-1"])
    monkeypatch.setattr(
        archive,
        "_cc_find_capture",
        lambda crawl, url, timeout: {
            "url": url,
            "timestamp": "20240101120000",
            "filename": "f",
            "offset": 1,
            "length": 2,
        },
    )
    monkeypatch.setattr(archive, "_cc_warc_response", lambda *_a: (200, "text/html", _SNAPSHOT))

    record, timestamp = asyncio.run(archive.commoncrawl_fetch(_URL))

    assert record.body == _SNAPSHOT
    assert record.final_url == _URL
    assert timestamp == "20240101120000"


@pytest.mark.parametrize(
    "url",
    ["http://127.0.0.1/x", "https://archive.org/x", "https://index.commoncrawl.org/x"],
)
def test_commoncrawl_fetch_refuses_local_and_archive_hosts(url):
    with pytest.raises(PortError, match="not recoverable"):
        asyncio.run(archive.commoncrawl_fetch(url))


def test_commoncrawl_fetch_without_a_crawl_list_is_typed(monkeypatch):
    monkeypatch.setattr(archive, "_cc_crawls", lambda: [])
    with pytest.raises(PortError, match="crawl list unavailable"):
        asyncio.run(archive.commoncrawl_fetch(_URL))


def test_commoncrawl_fetch_walks_every_crawl_before_giving_up(monkeypatch):
    crawls = []
    monkeypatch.setattr(archive, "_cc_crawls", lambda: ["CC-MAIN-2", "CC-MAIN-1"])

    def find(crawl, url, timeout):
        crawls.append(crawl)
        if crawl == "CC-MAIN-2":
            return None
        return {"url": url, "timestamp": "t", "filename": "f", "offset": 1, "length": 2}

    monkeypatch.setattr(archive, "_cc_find_capture", find)
    monkeypatch.setattr(archive, "_cc_warc_response", lambda *_a: (200, "text/html", _SNAPSHOT))

    record, _ = asyncio.run(archive.commoncrawl_fetch(_URL))

    assert crawls == ["CC-MAIN-2", "CC-MAIN-1"]
    assert record.body == _SNAPSHOT


@pytest.mark.parametrize(
    "parsed",
    [None, (404, "text/html", _SNAPSHOT), (200, "text/html", b"")],
    ids=["unreadable-warc", "http-error", "empty-body"],
)
def test_commoncrawl_fetch_skips_an_unusable_capture(monkeypatch, parsed):
    monkeypatch.setattr(archive, "_cc_crawls", lambda: ["CC"])
    monkeypatch.setattr(
        archive,
        "_cc_find_capture",
        lambda _c, _u, _t: {"url": _URL, "timestamp": "t", "filename": "f", "offset": 1, "length": 2},
    )
    monkeypatch.setattr(archive, "_cc_warc_response", lambda *_a: parsed)

    with pytest.raises(PortError, match="commoncrawl: no capture"):
        asyncio.run(archive.commoncrawl_fetch(_URL))


# --- discovery.py -------------------------------------------------------------


def test_urls_rejects_an_empty_seed_before_any_fetch(monkeypatch):
    monkeypatch.setattr(discovery, "urlopen", lambda *a, **k: pytest.fail("fetch attempted"))
    assert discovery.SitemapDiscoveryPort().urls("") == []


def test_urls_collects_every_link_from_llms_txt(monkeypatch):
    body = b"[guide](/guide) [api](/api)"
    monkeypatch.setattr(discovery, "urlopen", lambda req, timeout=None: _FakeUrlResponse(body))
    assert discovery.SitemapDiscoveryPort().urls("https://example.test/llms.txt") == [
        "https://example.test/guide",
        "https://example.test/api",
    ]


def test_urls_stops_when_llms_links_fill_the_url_budget(monkeypatch):
    body = b"[a](/a) [b](/b) [c](/c)"
    monkeypatch.setattr(discovery, "urlopen", lambda req, timeout=None: _FakeUrlResponse(body))
    assert discovery.SitemapDiscoveryPort(max_urls=2).urls("https://example.test/llms.txt") == [
        "https://example.test/a",
        "https://example.test/b",
    ]


def test_llms_links_ignores_non_page_hrefs():
    links = discovery._llms_links(
        "[a](#top) [b](mailto:x@y.test) [c](ftp://host/f) [d](relative) [e](/kept) "
        "[f](https://other.test/kept)",
        "https://example.test",
        10,
    )
    # Same origin only: a hostile llms.txt cannot point the crawler elsewhere.
    assert links == ["https://example.test/kept"]


def test_llms_links_deduplicates_repeated_targets():
    links = discovery._llms_links(
        "[guide](/guide) [guide again](/guide) [api](/api)",
        "https://example.test",
        10,
    )
    assert links == ["https://example.test/guide", "https://example.test/api"]


def test_urls_tolerates_a_sitemap_document_the_parser_cannot_parse(monkeypatch):
    body = b"<urlset><url><loc>https://example.test/broken</loc></url></urlset>"
    attempts = []

    def explode(text):
        attempts.append(text)
        raise ValueError("bad xml")

    monkeypatch.setattr(discovery, "urlopen", lambda req, timeout=None: _FakeUrlResponse(body))
    monkeypatch.setattr(discovery, "sitemap_from_str", explode)

    assert discovery.SitemapDiscoveryPort().urls("https://example.test/sitemap.xml") == []
    assert attempts


_URLSET = (
    '<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
    "<url><loc>https://example.test/a</loc></url>"
    "<url><loc>https://example.test/b</loc></url>"
    "</urlset>"
)
_INDEX = (
    '<?xml version="1.0"?><sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
    "<sitemap><loc>https://example.test/child.xml</loc></sitemap>"
    "<sitemap><loc>https://example.test/child.xml</loc></sitemap>"
    "</sitemapindex>"
)


def test_urls_reads_pages_and_child_sitemaps(monkeypatch):
    fetched = []

    def fake(req, timeout=None):
        fetched.append(req.full_url)
        return _FakeUrlResponse(_URLSET.encode() if "child.xml" in req.full_url else _INDEX.encode())

    monkeypatch.setattr(discovery, "urlopen", fake)
    urls = discovery.SitemapDiscoveryPort().urls("https://example.test/index.xml")

    assert urls == ["https://example.test/a", "https://example.test/b"]
    assert fetched.count("https://example.test/child.xml") == 1


def test_urls_ignores_blank_and_repeated_page_entries(monkeypatch):
    pages = [
        SimpleNamespace(url=""),
        SimpleNamespace(url="https://example.test/a"),
        SimpleNamespace(url="https://example.test/a"),
        SimpleNamespace(url="https://example.test/b"),
    ]
    monkeypatch.setattr(
        discovery, "sitemap_from_str", lambda text: SimpleNamespace(pages=pages, sub_sitemaps=[])
    )
    monkeypatch.setattr(
        discovery, "urlopen", lambda req, timeout=None: _FakeUrlResponse(b"<urlset/>")
    )
    assert discovery.SitemapDiscoveryPort().urls("https://example.test/sitemap.xml") == [
        "https://example.test/a",
        "https://example.test/b",
    ]


def test_urls_stops_at_the_url_budget_inside_a_sitemap(monkeypatch):
    many = (
        '<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        + "".join(f"<url><loc>https://example.test/p{i}</loc></url>" for i in range(5))
        + "</urlset>"
    )
    monkeypatch.setattr(discovery, "urlopen", lambda req, timeout=None: _FakeUrlResponse(many.encode()))
    assert discovery.SitemapDiscoveryPort(max_urls=2).urls("https://example.test/sitemap.xml") == [
        "https://example.test/p0",
        "https://example.test/p1",
    ]


def test_sitemap_directive_adds_a_child_document(monkeypatch):
    # Repeated directives must not fetch the same child twice.
    directive = (
        "Sitemap: https://example.test/child.xml\n"
        "Sitemap: https://example.test/child.xml\n"
    )
    fetched = []

    def fake(req, timeout=None):
        fetched.append(req.full_url)
        return _FakeUrlResponse(_URLSET.encode() if "child.xml" in req.full_url else directive.encode())

    monkeypatch.setattr(discovery, "urlopen", fake)
    assert discovery.SitemapDiscoveryPort().urls("https://example.test/index.txt") == [
        "https://example.test/a",
        "https://example.test/b",
    ]
    assert fetched.count("https://example.test/child.xml") == 1


def test_sitemap_cannot_redirect_the_crawler_to_another_origin(monkeypatch):
    index = (
        '<?xml version="1.0"?><sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        "<sitemap><loc>https://evil.test/child.xml</loc></sitemap></sitemapindex>"
    )
    fetched = []

    def fake(req, timeout=None):
        fetched.append(req.full_url)
        return _FakeUrlResponse(index.encode())

    monkeypatch.setattr(discovery, "urlopen", fake)
    assert discovery.SitemapDiscoveryPort().urls("https://example.test/index.xml") == []
    assert fetched == [
        "https://example.test/index.xml",
        "https://example.test/robots.txt",
        "https://example.test/sitemap.xml",
        "https://example.test/llms.txt",
    ]


def test_sitemap_documents_respect_the_document_budget(monkeypatch):
    index = (
        '<?xml version="1.0"?><sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        "<sitemap><loc>https://example.test/child.xml</loc></sitemap></sitemapindex>"
    )
    fetched = []
    monkeypatch.setattr(discovery, "urlopen", lambda req, timeout=None: fetched.append(req.full_url) or _FakeUrlResponse(index.encode()))

    assert discovery.SitemapDiscoveryPort(max_docs=1).urls("https://example.test/index.xml") == []
    assert fetched == ["https://example.test/index.xml"]


def test_sitemap_frontier_respects_the_document_budget(monkeypatch):
    index = (
        '<?xml version="1.0"?><sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        "<sitemap><loc>https://example.test/child1.xml</loc></sitemap>"
        "<sitemap><loc>https://example.test/child2.xml</loc></sitemap>"
        "<sitemap><loc>https://example.test/child3.xml</loc></sitemap>"
        "</sitemapindex>"
    )
    fetched = []

    def fake(req, timeout=None):
        fetched.append(req.full_url)
        return _FakeUrlResponse(index.encode() if req.full_url.endswith("index.xml") else _URLSET.encode())

    monkeypatch.setattr(discovery, "urlopen", fake)
    urls = discovery.SitemapDiscoveryPort(max_docs=2).urls("https://example.test/index.xml")

    assert urls == ["https://example.test/a", "https://example.test/b"]
    assert "https://example.test/child3.xml" not in fetched


def test_circular_sitemap_indexes_terminate(monkeypatch):
    index = (
        '<?xml version="1.0"?><sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        "<sitemap><loc>https://example.test/child.xml</loc></sitemap>"
        "</sitemapindex>"
    )
    round_trip = (
        '<?xml version="1.0"?><sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        "<sitemap><loc>https://example.test/index.xml</loc></sitemap>"
        "</sitemapindex>"
    )

    def fake(req, timeout=None):
        if req.full_url.endswith("child.xml"):
            return _FakeUrlResponse(round_trip.encode())
        return _FakeUrlResponse(index.encode())

    monkeypatch.setattr(discovery, "urlopen", fake)
    assert discovery.SitemapDiscoveryPort().urls("https://example.test/index.xml") == []


def test_urls_returns_nothing_for_an_oversized_document(monkeypatch):
    monkeypatch.setattr(discovery, "urlopen", lambda req, timeout=None: _FakeUrlResponse(b"x" * 9))
    assert discovery.SitemapDiscoveryPort(max_doc_bytes=8).urls("https://example.test/sitemap.xml") == []


def test_corrupt_gzip_sitemap_yields_no_urls(monkeypatch):
    corrupt = b"\x1f\x8b" + b"not actually gzip"
    gunzips = []
    real_gunzip = discovery.gunzip

    def spy(data, max_output_bytes=None):
        gunzips.append(data)
        return real_gunzip(data, max_output_bytes=max_output_bytes)

    monkeypatch.setattr(discovery, "urlopen", lambda req, timeout=None: _FakeUrlResponse(corrupt))
    monkeypatch.setattr(discovery, "gunzip", spy)

    assert discovery.SitemapDiscoveryPort().urls("https://example.test/sitemap.xml.gz") == []
    assert gunzips


def test_allowed_blocks_paths_disallowed_by_robots(monkeypatch):
    robots = b"User-agent: *\nDisallow: /private\n"
    fetched = []

    def fake(req, timeout=None):
        fetched.append(req.full_url)
        return _FakeUrlResponse(robots)

    monkeypatch.setattr(discovery, "urlopen", fake)
    port = discovery.SitemapDiscoveryPort()

    assert port.allowed("https://example.test/private/secret") is False
    assert port.allowed("https://example.test/public/page") is True
    assert fetched == ["https://example.test/robots.txt"]
    assert discovery.SitemapDiscoveryPort(respect_robots=False).allowed(
        "https://example.test/private/secret"
    ) is True


def test_unreachable_robots_falls_back_to_allow_all(monkeypatch):
    def down(req, timeout=None):
        raise URLError("no robots.txt")

    monkeypatch.setattr(discovery, "urlopen", down)
    port = discovery.SitemapDiscoveryPort()

    assert port.allowed("https://example.test/anything") is True
    assert port.allowed("https://example.test/anything-else") is True


def test_robots_crawl_delay_paces_follow_up_fetches(monkeypatch):
    robots = "User-agent: crawl-discovery\nCrawl-delay: 5\nDisallow: /private\n"
    sleeps = []
    monkeypatch.setattr(
        discovery,
        "time",
        SimpleNamespace(monotonic=lambda: 100.0, sleep=sleeps.append),
    )

    def fake(req, timeout=None):
        if req.full_url.endswith("/robots.txt"):
            return _FakeUrlResponse(robots.encode())
        return _FakeUrlResponse(b"<urlset></urlset>")

    monkeypatch.setattr(discovery, "urlopen", fake)
    port = discovery.SitemapDiscoveryPort()

    assert port.allowed("https://example.test/private") is False
    port._get("https://example.test/sitemap.xml")

    assert port._delays == {"https://example.test": 5.0}
    assert sleeps == [5.0]


@pytest.mark.parametrize(
    "failure",
    [
        HTTPError("https://example.test/x", 500, "boom", {}, None),
        URLError("no route"),
        OSError("socket gone"),
        ValueError("bad url"),
    ],
    ids=["http-error", "url-error", "os-error", "value-error"],
)
def test_get_maps_fetch_failures_to_none(monkeypatch, failure):
    def boom(req, timeout=None):
        raise failure

    monkeypatch.setattr(discovery, "urlopen", boom)
    assert discovery.SitemapDiscoveryPort()._get("https://example.test/x") is None


# --- http.py ------------------------------------------------------------------


class _HttpResponse:
    def __init__(self, status=200, headers=None, url="https://example.test/", chunks=None,
                 content_length=None):
        self.status_code = status
        self.headers = dict(headers or {})
        if content_length is not None:
            self.headers.setdefault("content-length", str(content_length))
        self.url = url
        self._chunks = chunks if chunks is not None else [b"<p>ok</p>"]

    async def aclose(self):
        return None

    async def aiter_content(self):
        for chunk in self._chunks:
            yield chunk


class _FakePool:
    """Serves the one injected fake client for every checkout."""

    def __init__(self, client):
        self._client = client

    @contextlib.asynccontextmanager
    async def session(self):
        yield self._client


def _http_port(client, **kwargs):
    port = http_mod.HttpFetchPort(
        allow_local_fixture=True, limiter=AsyncLimiter(100, 1), **kwargs
    )
    port._pool = _FakePool(client)
    return port


def test_fetch_returns_the_decoded_body():
    async def get(url, **kwargs):
        return _HttpResponse(200, url=url, chunks=[b"hello ", b"world"], content_length=11)

    record = asyncio.run(_http_port(SimpleNamespace(get=get)).fetch("https://example.test/x"))

    assert record.body == b"hello world"
    assert record.status == 200
    assert record.final_url == "https://example.test/x"


def test_redirect_without_location_is_typed():
    async def get(url, **kwargs):
        return _HttpResponse(302)

    with pytest.raises(PortError, match="redirect without Location"):
        asyncio.run(_http_port(SimpleNamespace(get=get)).fetch("https://example.test/start"))


def test_redirect_loop_is_bounded():
    async def get(url, **kwargs):
        return _HttpResponse(301, {"Location": b"/loop"}, url=url)

    with pytest.raises(PortError, match="too many redirects"):
        asyncio.run(_http_port(SimpleNamespace(get=get)).fetch("https://example.test/x"))


def test_non_retryable_network_error_is_typed():
    async def get(url, **kwargs):
        raise OSError("dns lookup died")

    port = _http_port(SimpleNamespace(get=get))
    with pytest.raises(PortError, match="fetch failed for https://example.test/x: dns lookup died"):
        asyncio.run(port.fetch("https://example.test/x"))


def _alt_client(monkeypatch, get):
    class _AltClient:
        async def get(self, url, **kwargs):
            return await get(url, **kwargs)

        async def close(self):
            pass

    monkeypatch.setattr(http_mod, "_client_for", lambda target, timeout: _AltClient())


def test_a_block_retries_once_with_another_shape(monkeypatch):
    calls = []

    async def get(url, **kwargs):
        calls.append("primary")
        return _HttpResponse(403, url=url)

    async def alt_get(url, **kwargs):
        calls.append("alt")
        return _HttpResponse(200, url=url, chunks=[b"ok"], content_length=2)

    _alt_client(monkeypatch, alt_get)
    record = asyncio.run(_http_port(SimpleNamespace(get=get)).fetch("https://example.test/x"))

    assert (record.status, record.body) == (200, b"ok")
    assert calls == ["primary", "alt"]


def test_a_405_is_escalated_like_a_403(monkeypatch):
    async def get(url, **kwargs):
        return _HttpResponse(405, url=url)

    async def alt_get(url, **kwargs):
        return _HttpResponse(200, url=url, chunks=[b"ok"], content_length=2)

    _alt_client(monkeypatch, alt_get)
    record = asyncio.run(_http_port(SimpleNamespace(get=get)).fetch("https://example.test/x"))

    assert (record.status, record.body) == (200, b"ok")


_AKAMAI_202_CHALLENGE = (
    b'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"/>'
    b"<title>Access Denied</title></head><body>"
    b'<div id="challenge-stage"><script src="/_sec/verify?provider=interstitial">'
    b"</script>Attention Required! verify you are not a robot</div></body></html>"
)


def test_a_202_challenge_is_escalated_like_a_403(monkeypatch):
    # Measured 2026-12-28 on the TRACE v6 sample: espn.com answers the
    # chrome131 client shape with 202 + a 2KB Akamai challenge and answers
    # chrome152/firefox135 with the real 179KB page. The status-only ladder
    # (403/405) never saw it.
    calls = []

    async def get(url, **kwargs):
        calls.append("primary")
        return _HttpResponse(202, url=url, chunks=[_AKAMAI_202_CHALLENGE],
                             content_length=len(_AKAMAI_202_CHALLENGE))

    async def alt_get(url, **kwargs):
        calls.append("alt")
        return _HttpResponse(200, url=url, chunks=[b"ok"], content_length=2)

    _alt_client(monkeypatch, alt_get)
    record = asyncio.run(_http_port(SimpleNamespace(get=get)).fetch("https://example.test/x"))

    assert (record.status, record.body) == (200, b"ok")
    assert calls == ["primary", "alt"]


def test_a_plain_202_is_never_escalated(monkeypatch):
    # A legit 202 API envelope must not pay the alternate shape.
    calls = []

    async def get(url, **kwargs):
        calls.append("primary")
        body = b'{"accepted": true, "job": "queued"}'
        return _HttpResponse(202, url=url, chunks=[body], content_length=len(body))

    _alt_client(monkeypatch, get)
    record = asyncio.run(_http_port(SimpleNamespace(get=get)).fetch("https://example.test/x"))

    assert record.status == 202
    assert calls == ["primary"]


def test_a_block_keeps_the_first_record_when_the_alternate_blocks_too(monkeypatch):
    async def get(url, **kwargs):
        return _HttpResponse(403, url=url)

    _alt_client(monkeypatch, get)
    record = asyncio.run(_http_port(SimpleNamespace(get=get)).fetch("https://example.test/x"))

    assert record.status == 403


def test_a_failing_alternate_keeps_the_primary_record(monkeypatch):
    async def get(url, **kwargs):
        return _HttpResponse(403, url=url)

    async def alt_get(url, **kwargs):
        raise OSError("dns died")

    _alt_client(monkeypatch, alt_get)
    record = asyncio.run(_http_port(SimpleNamespace(get=get)).fetch("https://example.test/x"))

    assert record.status == 403


def test_timeout_is_classified_for_the_transport_retry_budget():
    async def get(url, **kwargs):
        raise TimeoutError("read timed out")

    port = _http_port(SimpleNamespace(get=get), max_delay_s=0.0)
    with pytest.raises(
        http_mod._RetryableTransport,
        match="transport error for https://example.test/x: read timed out",
    ):
        asyncio.run(port.fetch("https://example.test/x"))


def test_connection_reset_during_send_is_classified_for_the_transport_retry_budget():
    """curl code 55 (send failure, connection reset by peer) is transient too.

    The transport retry set covered recv (56) but not send (55): a reset that
    landed while the request was being sent surfaced as a fatal PortError and
    failed tests/integration/test_transport_retry.py under load.
    """
    from curl_cffi import CurlError

    async def get(url, **kwargs):
        raise CurlError(
            "Failed to perform, curl: (55) Send failure: Connection reset by peer",
            code=55,
        )

    port = _http_port(SimpleNamespace(get=get), max_delay_s=0.0)
    with pytest.raises(
        http_mod._RetryableTransport,
        match="transport error for https://example.test/x",
    ):
        asyncio.run(port.fetch("https://example.test/x"))


def test_server_error_is_retried_with_the_response_attached():
    async def get(url, **kwargs):
        return _HttpResponse(503, url=url, chunks=[b"busy"])

    port = _http_port(SimpleNamespace(get=get), max_delay_s=0.0)
    with pytest.raises(http_mod._RetryableStatus) as info:
        asyncio.run(port.fetch("https://example.test/x"))

    assert info.value.record.status == 503
    assert info.value.record.body == b"busy"


def test_transport_retry_cap_only_counts_transport_failures():
    stop = http_mod._StopTransportAttempts()

    def state(attempt, exception, has_outcome=True):
        outcome = None if not has_outcome else SimpleNamespace(exception=lambda: exception)
        return SimpleNamespace(outcome=outcome, attempt_number=attempt)

    transport = http_mod._RetryableTransport("https://example.test/x", TimeoutError("t"))
    status = http_mod._RetryableStatus(
        FetchRecord(url="u", status=503, body=b"", final_url="u")
    )

    assert stop(state(1, transport)) is False
    assert stop(state(3, transport)) is True
    assert stop(state(9, status)) is False
    assert stop(state(1, None, has_outcome=False)) is False


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("http://[::1", "malformed URL"),
        ("ftp://example.test/x", "unsupported scheme: ftp"),
        ("https:///path", "URL has no host"),
    ],
)
def test_fetch_rejects_unusable_urls(url, message):
    port = http_mod.HttpFetchPort(allow_local_fixture=True, limiter=AsyncLimiter(100, 1))
    with pytest.raises(PortError, match=message):
        asyncio.run(port.fetch(url))


def test_fetch_blocks_names_that_resolve_to_private_addresses(monkeypatch):
    monkeypatch.setattr(http_mod, "is_public_host", lambda host, resolve, **_: False)
    port = http_mod.HttpFetchPort(limiter=AsyncLimiter(100, 1))
    with pytest.raises(PortError, match="non-public address blocked: secret.test"):
        asyncio.run(port.fetch("https://secret.test/x"))


def test_client_is_created_once_and_reused():
    port = http_mod.HttpFetchPort(timeout=15)
    pool = port._pool_or_new()

    assert isinstance(pool, http_mod.SessionPool)
    assert port._pool_or_new() is pool

    # One idle session is checked back in and reused, not rebuilt.
    async def checkout_twice():
        async with pool.session() as first:
            assert isinstance(first, http_mod.AsyncSession)
        async with pool.session() as second:
            assert second is first

    asyncio.run(checkout_twice())


def test_shared_limiters_give_one_bucket_per_host():
    shared = {}
    first = http_mod.HttpFetchPort(shared_limiters=shared)
    second = http_mod.HttpFetchPort(shared_limiters=shared)
    limiter = first._limiter_for("https://one.test/x")

    assert first._limiter_for("https://one.test/y") is limiter
    assert second._limiter_for("https://one.test/z") is limiter


def test_fetch_returns_a_bounded_prefix_for_a_declared_oversize_html_response():
    async def get(url, **kwargs):
        return _HttpResponse(200, url=url, chunks=[b"tiny"], content_length=1000)

    port = _http_port(SimpleNamespace(get=get), max_bytes=100)
    record = asyncio.run(port.fetch("https://example.test/x"))

    assert record.body == b"tiny"
    assert record.truncated is True


def test_fetch_returns_a_bounded_prefix_for_a_body_that_grows_past_the_cap():
    async def get(url, **kwargs):
        return _HttpResponse(200, url=url, chunks=[b"123456", b"78901"])

    port = _http_port(SimpleNamespace(get=get), max_bytes=10, max_decompressed=10)
    record = asyncio.run(port.fetch("https://example.test/x"))

    assert record.body == b"1234567890"
    assert record.truncated is True


def test_fetch_admits_a_pdf_by_content_type():
    body = b"%PDF-1.4" + b"0" * 120
    headersets = (
        {b"content-type": b"application/pdf"},
        {"content-type": "application/pdf"},
    )

    for headers in headersets:
        async def get(url, **kwargs):
            return _HttpResponse(
                200,
                headers,
                url=url,
                chunks=[body],
                content_length=9_736_777,
            )

        port = _http_port(SimpleNamespace(get=get), max_bytes=8_388_608)
        assert asyncio.run(port.fetch("https://example.test/x.pdf")).body == body


# --- markdown.py --------------------------------------------------------------


def test_whitespace_only_html_renders_empty():
    assert markdown.render_markdown("  \n\t  ") == ""


def test_render_markdown_uses_the_markdown_converter_output():
    rendered = markdown.render_markdown(
        "<h1>Title</h1><p>Hello <a href='https://example.test'>world</a>.</p>"
    )

    assert "[world](https://example.test)" in rendered
    assert "<h1>" not in rendered
    assert "<p>" not in rendered


def test_markdown_converter_failure_falls_back_to_plain_text(monkeypatch):
    def explode(*args, **kwargs):
        raise RuntimeError("converter crashed")

    monkeypatch.setattr(trafilatura, "extract", explode)
    assert markdown.render_markdown("<p>still here</p>") == "still here"


def test_markdown_floor_drops_script_and_navigation_markup():
    # Boilerplate-only markup: trafilatura yields nothing, the lxml floor runs.
    assert markdown.render_markdown("<script>alert(1)</script><nav>menu</nav>") == ""


def test_document_no_parser_can_read_renders_empty():
    # trafilatura yields nothing and lxml refuses to parse the truncated tag.
    assert markdown.render_markdown("<!") == ""


def test_llms_txt_cross_origin_links_are_dropped():
    text = "- [ok](https://example.test/a)\n- [evil](https://evil.test/page)\n"
    urls = discovery._llms_links(text, "https://example.test/llms.txt", 10)
    assert urls == ["https://example.test/a"]
