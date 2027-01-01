import asyncio
import json
import urllib.request

import pytest

from crawl import pipeline
from crawl.adapters import archive
from crawl.ports import FetchPort, FetchRecord, PortError
from crawl.resources import resource_scope
from crawl.state import CrawlContext

AVAIL = json.dumps(
    {"archived_snapshots": {"closest": {
        "available": True, "timestamp": "20240101120000",
        "url": "https://web.archive.org/web/20240101120000/https://example.test/x"}}}
).encode()
SNAPSHOT = (
    b"<html><head><title>Archived</title></head>"
    b"<body><p>archived content here, captured by the wayback snapshot lane "
    b"for this test.</p></body></html>"
)


class _Resp:
    def __init__(self, body, status=200, url="", headers=None):
        self.body, self.status, self.url = body, status, url
        self.headers = headers or {}

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_wayback_fetch_returns_snapshot(monkeypatch):
    calls = []

    def fake_urlopen(req, timeout=None):
        calls.append(req.full_url)
        if "wayback/available" in req.full_url:
            return _Resp(AVAIL, url=req.full_url)
        return _Resp(SNAPSHOT, url="https://web.archive.org/web/20240101120000/https://example.test/x")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    rec, ts = asyncio.run(archive.wayback_fetch("https://example.test/x"))
    assert ts == "20240101120000"
    assert rec.body == SNAPSHOT
    assert any("wayback/available" in c for c in calls)


def test_wayback_no_snapshot_raises(monkeypatch):
    monkeypatch.setattr(
        urllib.request, "urlopen",
        lambda req, timeout=None: _Resp(json.dumps({"archived_snapshots": {}}).encode()),
    )
    with pytest.raises(PortError):
        asyncio.run(archive.wayback_fetch("https://example.test/x"))


def test_wayback_skips_local_target():
    with pytest.raises(PortError):
        asyncio.run(archive.wayback_fetch("http://127.0.0.1/x"))


def test_pipeline_recovers_via_wayback_and_labels_archived(make_request, monkeypatch):
    req = make_request("https://example.test/gone", cache_mode="bypass")

    class DeadFetch(FetchPort):
        async def fetch(self, url):
            raise PortError("403 blocked")

    async def fake_wayback(url, *, timeout=20.0):
        return (
            FetchRecord(url=url, status=200, body=SNAPSHOT,
                        final_url=f"https://web.archive.org/web/20240101120000/{url}"),
            "20240101120000",
        )

    monkeypatch.setattr(pipeline, "wayback_fetch", fake_wayback)

    async def go():
        async with resource_scope(req.request_id) as scope:
            ctx = CrawlContext(request_id=req.request_id)
            return await pipeline.run(req, ctx, scope, fetch_port=DeadFetch())

    result = asyncio.run(go())
    assert result.status == "ok"
    assert result.fields["archived"] is True
    assert result.fields["archive_source"] == "wayback"
    assert result.fields["archive_timestamp"] == "20240101120000"
    assert "archived content" in result.fields["text"]


def test_closest_ts_from_url_field(monkeypatch):
    avail = json.dumps({"archived_snapshots": {"closest": {
        "available": True,
        "url": "https://web.archive.org/web/20240101120000/https://x.test/"}}}).encode()
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=None: _Resp(avail))
    assert archive._closest_ts("https://x.test/", 5) == "20240101120000"


def test_closest_ts_bad_json(monkeypatch):
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=None: _Resp(b"not json"))
    assert archive._closest_ts("https://x.test/", 5) == ""


def test_closest_ts_http_error(monkeypatch):
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=None: _Resp(b"", status=500))
    assert archive._closest_ts("https://x.test/", 5) == ""


def test_closest_ts_unreachable(monkeypatch):
    def boom(req, timeout=None):
        raise OSError("down")

    monkeypatch.setattr(urllib.request, "urlopen", boom)
    assert archive._closest_ts("https://x.test/", 5) == ""


def test_wayback_snapshot_http_error(monkeypatch):
    def fake(req, timeout=None):
        if "available" in req.full_url:
            return _Resp(AVAIL)
        return _Resp(b"", status=404)

    monkeypatch.setattr(urllib.request, "urlopen", fake)
    with pytest.raises(PortError):
        asyncio.run(archive.wayback_fetch("https://example.test/x"))


def test_wayback_empty_snapshot_body(monkeypatch):
    def fake(req, timeout=None):
        if "available" in req.full_url:
            return _Resp(AVAIL)
        return _Resp(b"", status=200)

    monkeypatch.setattr(urllib.request, "urlopen", fake)
    with pytest.raises(PortError):
        asyncio.run(archive.wayback_fetch("https://example.test/x"))


def test_archive_today_rotates_hosts(monkeypatch):
    seen = []

    def fake(req, timeout=None):
        seen.append(req.full_url)
        if "archive.ph" in req.full_url:
            return _Resp(b"", status=503)
        return _Resp(SNAPSHOT, url=req.full_url)

    monkeypatch.setattr(urllib.request, "urlopen", fake)
    rec, ts = asyncio.run(archive.archive_today_fetch("https://example.test/x"))
    assert rec.body == SNAPSHOT
    assert ts == ""  # never fabricate a timestamp
    assert "archive.ph" in seen[0] and "archive.md" in seen[1]


def test_archive_today_no_snapshot(monkeypatch):
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=None: _Resp(b"", status=404))
    with pytest.raises(PortError):
        asyncio.run(archive.archive_today_fetch("https://example.test/x"))


def test_archive_today_skips_local():
    with pytest.raises(PortError):
        asyncio.run(archive.archive_today_fetch("http://127.0.0.1/x"))


def test_cc_url_match_and_scan():
    assert archive._cc_url_match("https://www.Example.com/a/", "http://example.com/a") is True
    assert archive._cc_url_match("https://x.test/a", "https://y.test/a") is False
    line = (
        b"com,example)/a 20240101120000 "
        + json.dumps({"url": "http://example.com/a", "status": "200", "mime": "text/html",
                      "filename": "f.warc.gz", "offset": 5, "length": 9}).encode()
    )
    cap = archive._cc_scan_block(line, "https://example.com/a")
    assert cap is not None
    assert cap["timestamp"] == "20240101120000"
    assert archive._cc_scan_block(line + b"\n" + b"bad", "https://other.test/a") is None


def test_cc_find_capture_binary_search(monkeypatch):
    import gzip

    hint = archive._cc_urlkey("https://x.test/a").encode()
    cluster_line = hint + b" 0 cdxx.gz 0 20 0\n"
    cdx = gzip.compress(
        b"test,x)/a 20240101120000 "
        + json.dumps({"url": "https://x.test/a", "status": "200", "mime": "text/html",
                      "filename": "f.warc.gz", "offset": 5, "length": 9}).encode()
    )

    def fake(req, timeout=None):
        if "cluster.idx" in req.full_url:
            if req.get_header("Range") == "bytes=0-0":
                return _Resp(b"", status=206, headers={"Content-Range": f"bytes 0-0/{len(cluster_line)}"})
            return _Resp(cluster_line, status=206, headers={})
        return _Resp(cdx, status=206, headers={})

    monkeypatch.setattr(urllib.request, "urlopen", fake)
    cap = archive._cc_find_capture("CC-MAIN-1", "https://x.test/a", 5)
    assert cap is not None and cap["filename"] == "f.warc.gz"
    assert archive._cc_find_capture.__name__ == "_cc_find_capture"


def test_cc_find_capture_no_index(monkeypatch):
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=None: _Resp(b"", status=500))
    assert archive._cc_find_capture("CC-MAIN-1", "https://x.test/a", 5) is None


def test_cc_crawls_and_warc(monkeypatch):
    monkeypatch.setattr(
        urllib.request, "urlopen",
        lambda req, timeout=None: _Resp(json.dumps([{"id": "CC-MAIN-1"}, {"id": "CC-MAIN-0"}]).encode()),
    )
    assert archive._cc_crawls()[:2] == ["CC-MAIN-1", "CC-MAIN-0"]

    import gzip

    record = gzip.compress(
        b"WARC/1.0\r\n\r\nHTTP/1.1 200 OK\r\nContent-Type: text/html\r\n\r\n" + SNAPSHOT
    )
    monkeypatch.setattr(
        urllib.request, "urlopen",
        lambda req, timeout=None: _Resp(record, status=206, headers={"Content-Range": "bytes 0-9/10"}),
    )
    code, ctype, body = archive._cc_warc_response("f.warc.gz", 0, len(record), 5)
    assert code == 200 and "html" in ctype and body == SNAPSHOT


def test_commoncrawl_fetch_uses_helpers(monkeypatch):
    monkeypatch.setattr(archive, "_cc_crawls", lambda: ["CC-MAIN-1"])
    monkeypatch.setattr(
        archive, "_cc_find_capture",
        lambda crawl, url, timeout: {"url": url, "timestamp": "20240101120000",
                                     "filename": "f", "offset": 1, "length": 2},
    )
    monkeypatch.setattr(archive, "_cc_warc_response", lambda _f, _o, _l, _t: (200, "text/html", SNAPSHOT))
    rec, ts = asyncio.run(archive.commoncrawl_fetch("https://example.test/x"))
    assert rec.body == SNAPSHOT and ts == "20240101120000"


def test_commoncrawl_skips_local():
    with pytest.raises(PortError):
        asyncio.run(archive.commoncrawl_fetch("http://127.0.0.1/x"))


def test_pipeline_archive_today_when_enabled(make_request, monkeypatch):
    req = make_request("https://example.test/gone", cache_mode="bypass")
    monkeypatch.setenv("CRAWL_ARCHIVE_TODAY", "1")

    class DeadFetch(FetchPort):
        async def fetch(self, url):
            raise PortError("blocked")

    async def no_wayback(url, *, timeout=20.0):
        raise PortError("no wayback")

    async def at_solve(url, *, timeout=15.0):
        return FetchRecord(url=url, status=200, body=SNAPSHOT, final_url=url), ""

    monkeypatch.setattr(pipeline, "wayback_fetch", no_wayback)
    monkeypatch.setattr(pipeline, "archive_today_fetch", at_solve)

    async def go():
        async with resource_scope(req.request_id) as scope:
            ctx = CrawlContext(request_id=req.request_id)
            return await pipeline.run(req, ctx, scope, fetch_port=DeadFetch())

    result = asyncio.run(go())
    assert result.fields["archive_source"] == "archive_today"
    assert "archived content" in result.fields["text"]


# --- coverage of the remaining branches / error paths ---

def test_is_local_branches():
    assert archive._is_local("localhost") is True
    assert archive._is_local("") is True
    assert archive._is_local("foo.localhost") is True
    assert archive._is_local("10.0.0.1") is True
    assert archive._is_local("8.8.8.8") is False


def test_wayback_snapshot_fetch_error(monkeypatch):
    def fake(url, timeout):
        if "available" in url:
            return AVAIL, 200, url
        raise OSError("snapshot down")

    monkeypatch.setattr(archive, "_get", fake)
    with pytest.raises(PortError):
        asyncio.run(archive.wayback_fetch("https://example.test/x"))


def test_archive_today_host_error_then_success(monkeypatch):
    def fake(url, timeout):
        if "archive.ph" in url:
            raise OSError("down")
        return SNAPSHOT, 200, url

    monkeypatch.setattr(archive, "_get", fake)
    rec, ts = asyncio.run(archive.archive_today_fetch("https://example.test/x"))
    assert rec.body == SNAPSHOT and ts == ""


def test_cc_crawls_error_branches(monkeypatch):
    def boom(_url, _timeout):
        raise OSError("down")

    monkeypatch.setattr(archive, "_get", boom)
    assert archive._cc_crawls() == []
    monkeypatch.setattr(archive, "_get", lambda _u, _t: (b"", 500, ""))
    assert archive._cc_crawls() == []
    monkeypatch.setattr(archive, "_get", lambda _u, _t: (b"not json", 200, ""))
    assert archive._cc_crawls() == []


def test_cc_urlkey_strips_www():
    assert archive._cc_urlkey("https://www.Example.COM/A/") == "com,example)/a"


def test_cc_url_match_prefix_and_exact():
    assert archive._cc_url_match("https://x.test/a/b", "https://x.test/a/b/c") is True
    assert archive._cc_url_match("https://x.test/a/b", "https://x.test/a/b/c", exact=True) is False
    assert archive._cc_url_match("https://x.test/a?b=1", "https://x.test/a?b=2") is False


def test_cc_scan_block_filters_and_prefix_best():
    def line(url, status="200", mime="text/html", filename="f", offset=5, length=9):
        return b"test,x)/a 20240101120000 " + json.dumps({
            "url": url, "status": status, "mime": mime,
            "filename": filename, "offset": offset, "length": length,
        }).encode()

    raw = b"\n".join([
        b"",
        line("https://x.test/denied", status="403"),
        line("https://x.test/plain", mime="text/plain"),
        line("https://x.test/nofile", filename=""),
        line("https://x.test/a/deeper"),  # prefix match becomes best
        line("https://x.test/a"),         # exact match wins
    ])
    cap = archive._cc_scan_block(raw, "https://x.test/a")
    assert cap["url"] == "https://x.test/a"


def _cc_initial(total=1, status=206):
    return (b"", status, {"content-range": f"bytes 0-0/{total}"})


def test_cc_find_capture_initial_guards(monkeypatch):
    def boom(_url, _header, _timeout):
        raise OSError("down")

    monkeypatch.setattr(archive, "_get_range", boom)
    assert archive._cc_find_capture("CC", "https://x.test/a", 5) is None
    monkeypatch.setattr(archive, "_get_range", lambda *_a: _cc_initial(status=500))
    assert archive._cc_find_capture("CC", "https://x.test/a", 5) is None
    monkeypatch.setattr(archive, "_get_range", lambda *_a: _cc_initial(total=0))
    assert archive._cc_find_capture("CC", "https://x.test/a", 5) is None


def test_cc_find_capture_bisect_branches(monkeypatch):
    hint = archive._cc_urlkey("https://x.test/a").encode()
    answers = [
        _cc_initial(total=1000),
        (b"no-newline", 206, {}),
        (b"head\nzzz-high\n", 206, {}),
    ]

    def fake(url, header, timeout):
        if "bytes=0-0" in header:
            return answers[0]
        if len(answers) > 2:
            return answers.pop(1)
        return (b"head\n" + hint + b" low\n", 206, {})

    monkeypatch.setattr(archive, "_get_range", fake)
    assert archive._cc_find_capture("CC", "https://x.test/a", 5) is None


def _bisect_fake(second, final=None):
    calls = []

    def fake(_url, header, _timeout):
        calls.append(header)
        if len(calls) == 1:
            return _cc_initial(total=4)
        if len(calls) == 2:
            if isinstance(second, OSError):
                raise second
            return second
        if isinstance(final, OSError):
            raise final
        return final or (b"", 206, {})

    return fake


def test_cc_find_capture_bisect_error_branches(monkeypatch):
    hint = archive._cc_urlkey("https://x.test/a").encode()

    monkeypatch.setattr(archive, "_get_range", _bisect_fake(OSError("mid down")))
    assert archive._cc_find_capture("CC", "https://x.test/a", 5) is None
    monkeypatch.setattr(archive, "_get_range", _bisect_fake((b"", 500, {})))
    assert archive._cc_find_capture("CC", "https://x.test/a", 5) is None
    monkeypatch.setattr(archive, "_get_range", _bisect_fake((b"head\nzzz-high\n", 206, {})))
    assert archive._cc_find_capture("CC", "https://x.test/a", 5) is None
    monkeypatch.setattr(archive, "_get_range", _bisect_fake(
        (b"head\n" + hint + b" low\n", 206, {}), OSError("window down")
    ))
    assert archive._cc_find_capture("CC", "https://x.test/a", 5) is None
    monkeypatch.setattr(archive, "_get_range", _bisect_fake(
        (b"head\n" + hint + b" low\n", 206, {}), (b"", 500, {})
    ))
    assert archive._cc_find_capture("CC", "https://x.test/a", 5) is None


def test_cc_find_capture_final_window_errors(monkeypatch):
    def fake(url, header, timeout):
        if "bytes=0-0" in header:
            return _cc_initial(total=1)
        raise OSError("window down")

    monkeypatch.setattr(archive, "_get_range", fake)
    assert archive._cc_find_capture("CC", "https://x.test/a", 5) is None


def test_cc_find_capture_index_negative(monkeypatch):
    def fake(url, header, timeout):
        if "bytes=0-0" in header:
            return _cc_initial(total=1)
        return (b"zzz block 0 10 0\n", 206, {})

    monkeypatch.setattr(archive, "_get_range", fake)
    assert archive._cc_find_capture("CC", "https://x.test/a", 5) is None


def test_cc_find_capture_cdx_branches(monkeypatch):
    hint = archive._cc_urlkey("https://x.test/a").encode()
    cdx_calls = []
    calls = []

    def fake(url, header, timeout):
        calls.append(header)
        if len(calls) == 1:  # first cluster probe
            return _cc_initial(total=1)
        if "cluster.idx" in url:  # final window: first key matches, rest sort after
            first = b" ".join([hint, b"0", b"blk", b"0", b"10", b"0"]) + b"\n"
            later = b" ".join([b"zzz", b"0", b"blk", b"0", b"10", b"0"]) + b"\n"
            return (first + later + later, 206, {})
        cdx_calls.append(1)
        if len(cdx_calls) == 1:
            return (b"", 500, {})
        if len(cdx_calls) == 2:
            raise OSError("cdx down")
        return (b"", 206, {})

    monkeypatch.setattr(archive, "_get_range", fake)
    assert archive._cc_find_capture("CC", "https://x.test/a", 5) is None
    assert len(cdx_calls) == 3


def test_split_header_block_forms():
    assert archive._split_header_block(b"A\r\n\r\nB") == (b"A", b"B")
    assert archive._split_header_block(b"A\n\nB") == (b"A", b"B")
    assert archive._split_header_block(b"no separator") is None


def _warc(http_response: bytes) -> bytes:
    import gzip

    return gzip.compress(b"WARC/1.0\r\n\r\n" + http_response)


def test_cc_warc_response_error_branches(monkeypatch):
    monkeypatch.setattr(archive, "_get_range", lambda *_a: (b"", 200, {}))
    assert archive._cc_warc_response("f", 0, 1, 5) is None

    def member_none(_url, _header, _timeout):
        import gzip

        return (gzip.compress(b"no header block"), 206, {})

    monkeypatch.setattr(archive, "_get_range", member_none)
    assert archive._cc_warc_response("f", 0, 1, 5) is None

    def no_head(_url, _header, _timeout):
        return (_warc(b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n"), 206, {})

    monkeypatch.setattr(archive, "_get_range", no_head)
    assert archive._cc_warc_response("f", 0, 1, 5) is None

    def broken(_url, _header, _timeout):
        raise OSError("range down")

    monkeypatch.setattr(archive, "_get_range", broken)
    assert archive._cc_warc_response("f", 0, 1, 5) is None


def test_cc_warc_response_content_encodings(monkeypatch):
    import gzip
    import zlib

    def replay(payload, encoding):
        head = b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n"
        if encoding:
            head += f"Content-Encoding: {encoding}\r\n".encode()
        return (_warc(head + b"\r\n" + payload), 206, {})

    monkeypatch.setattr(archive, "_get_range", lambda *_a: replay(gzip.compress(SNAPSHOT), "gzip"))
    assert archive._cc_warc_response("f", 0, 1, 5)[2] == SNAPSHOT
    monkeypatch.setattr(archive, "_get_range", lambda *_a: replay(zlib.compress(SNAPSHOT), "deflate"))
    assert archive._cc_warc_response("f", 0, 1, 5)[2] == SNAPSHOT
    monkeypatch.setattr(archive, "_get_range", lambda *_a: replay(SNAPSHOT, "br"))
    assert archive._cc_warc_response("f", 0, 1, 5) is None
    monkeypatch.setattr(archive, "_get_range", lambda *_a: replay(b"not gzip", "gzip"))
    assert archive._cc_warc_response("f", 0, 1, 5) is None


def test_commoncrawl_fetch_error_branches(monkeypatch):
    monkeypatch.setattr(archive, "_cc_crawls", lambda: [])
    with pytest.raises(PortError):
        asyncio.run(archive.commoncrawl_fetch("https://example.test/x"))

    monkeypatch.setattr(archive, "_cc_crawls", lambda: ["CC"])
    monkeypatch.setattr(archive, "_cc_find_capture", lambda _c, _u, _t: None)
    with pytest.raises(PortError):
        asyncio.run(archive.commoncrawl_fetch("https://example.test/x"))

    capture = {"url": "https://example.test/x", "timestamp": "20240101120000",
               "filename": "f", "offset": 1, "length": 2}
    monkeypatch.setattr(archive, "_cc_find_capture", lambda _c, _u, _t: capture)
    monkeypatch.setattr(archive, "_cc_warc_response", lambda *_a: None)
    with pytest.raises(PortError):
        asyncio.run(archive.commoncrawl_fetch("https://example.test/x"))

    monkeypatch.setattr(archive, "_cc_warc_response", lambda *_a: (404, "text/html", SNAPSHOT))
    with pytest.raises(PortError):
        asyncio.run(archive.commoncrawl_fetch("https://example.test/x"))
