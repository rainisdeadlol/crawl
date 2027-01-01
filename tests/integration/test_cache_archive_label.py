import asyncio

from crawl import pipeline
from crawl.adapters.cache import DiskCachePort
from crawl.ports import FetchPort, FetchRecord, PortError
from crawl.resources import resource_scope
from crawl.state import CrawlContext

URL = "https://example.test/recovered"
BODY = (b"<html><head><title>Recovered</title></head><body>"
        b"<p>archived copy, the snapshot body this cache label test "
        b"replays.</p></body></html>")


class FailingFetch(FetchPort):
    async def fetch(self, url: str) -> FetchRecord:
        raise PortError("origin down")


def _run(req, cache, monkeypatch):
    async def fake_wayback(url, timeout):
        return FetchRecord(url=url, status=200, body=BODY, final_url=url), "20260101120000"

    monkeypatch.setattr(pipeline, "wayback_fetch", fake_wayback)

    async def go():
        async with resource_scope(req.request_id) as scope:
            ctx = CrawlContext(request_id=req.request_id)
            return await pipeline.run(
                req, ctx, scope, fetch_port=FailingFetch(), cache_port=cache
            )

    return asyncio.run(go())


def test_cached_archive_keeps_its_label(tmp_path, make_request, monkeypatch):
    req = make_request(URL, cache_mode="read_write")
    cache = DiskCachePort(tmp_path / "c")
    try:
        first = _run(req, cache, monkeypatch)
        second = _run(req, cache, monkeypatch)
    finally:
        cache.close()
    assert first.status == second.status == "ok"
    assert first.fields["archive_source"] == "wayback"
    assert second.fields["archive_source"] == "wayback", (
        "a cached archive replay must not be reported as a live page"
    )
    assert second.fields["archive_timestamp"] == "20260101120000"
