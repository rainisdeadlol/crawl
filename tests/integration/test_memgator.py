"""MemGator aggregates archives Wayback alone cannot reach."""
from __future__ import annotations

import asyncio
import json

import pytest

from crawl import api, pipeline
from crawl.adapters import archive
from crawl.ports import FetchRecord, PortError

URL = "https://example.org/story"
TIMEMAP = json.dumps({
    "original_uri": URL,
    "mementos": {"list": [
        {"datetime": "20200101000000", "uri": "https://archive.md/20200101/example.org/story"},
        {"datetime": "20210101000000", "uri": "https://web.archive.org/web/20210101/example.org/story"},
    ]},
}).encode()


def test_memgator_returns_first_usable_memento(monkeypatch):
    calls = []

    def fake_get(url, timeout):
        calls.append(url)
        if url.startswith(archive._MEMGATOR):
            return TIMEMAP, 200, url
        return b"<html>archived story</html>", 200, url

    monkeypatch.setattr(archive, "_get", fake_get)
    record, ts = asyncio.run(archive.memgator_fetch(URL))
    assert record.status == 200
    assert b"archived story" in record.body
    assert ts == "20200101000000"
    assert calls[0].endswith("https%3A%2F%2Fexample.org%2Fstory")


def test_memgator_skips_failed_memento(monkeypatch):
    calls = []

    def fake_get(url, timeout):
        calls.append(url)
        if url.startswith(archive._MEMGATOR):
            return TIMEMAP, 200, url
        if len(calls) == 2 and "archive.md" in url:
            raise OSError("down")
        return b"<html>second memento</html>", 200, url

    monkeypatch.setattr(archive, "_get", fake_get)
    record, _ = asyncio.run(archive.memgator_fetch(URL))
    assert b"second memento" in record.body


@pytest.mark.parametrize("payload,status", [
    (b"", 500),
    (b"not json", 200),
    (b"{}", 200),
])
def test_memgator_rejects_bad_timemap(monkeypatch, payload, status):
    monkeypatch.setattr(archive, "_get", lambda url, timeout: (payload, status, url))
    with pytest.raises(PortError):
        asyncio.run(archive.memgator_fetch(URL))


def test_memgator_local_target_rejected():
    with pytest.raises(PortError):
        asyncio.run(archive.memgator_fetch("http://127.0.0.1/page"))


def test_pipeline_labels_memgator_recovery(make_request, monkeypatch):
    monkeypatch.setenv("CRAWL_KEENABLE_PUBLIC", "0")
    req = make_request(URL, "memgator-row", cache_mode="bypass")

    class FakeFetch:
        async def fetch(self, url):
            raise PortError("origin blocked")

    def fail_wayback(*a, **k):
        raise PortError("no wayback")
    monkeypatch.setattr(pipeline, "wayback_fetch", fail_wayback)

    async def fake_memgator(url, *, timeout):
        return (
            FetchRecord(
                url=url, status=200,
                body=b"<html>Aggregated article text with enough prose to pass the content gate.</html>",
                final_url=url,
            ),
            "20200101000000",
        )
    monkeypatch.setattr(pipeline, "memgator_fetch", fake_memgator)

    real_run = api.run

    async def run_with_fetch(request, ctx, scope, **kwargs):
        return await real_run(request, ctx, scope, fetch_port=FakeFetch(), **kwargs)

    monkeypatch.setattr(api, "run", run_with_fetch)
    result = asyncio.run(api.crawl(req))
    assert result.status == "ok"
    assert result.fields["archive_source"] == "memgator"
    assert result.fields["archived"] is True
