import asyncio

import pymupdf
from _fakes import FakeFetchPort

from crawl import pipeline
from crawl.adapters.cache import DiskCachePort
from crawl.ports import FetchPort, FetchRecord
from crawl.resources import resource_scope
from crawl.state import CrawlContext


def _pdf_bytes() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Hello PDF fixture")
    return doc.tobytes()


def _run(req, **ports):
    async def go():
        async with resource_scope(req.request_id) as scope:
            ctx = CrawlContext(request_id=req.request_id)
            return await pipeline.run(req, ctx, scope, **ports)

    return asyncio.run(go())


def test_pdf_body_routes_to_pdf_extractor(make_request):
    req = make_request("https://example.test/doc.pdf", cache_mode="bypass")
    fetch = FakeFetchPort({req.url: _pdf_bytes()})
    result = _run(req, fetch_port=fetch)
    assert result.status == "ok"
    assert "Hello PDF fixture" in result.fields["text"]


class CountingFetch(FetchPort):
    def __init__(self, body: bytes) -> None:
        self.n = 0
        self.body = body

    async def fetch(self, url: str) -> FetchRecord:
        self.n += 1
        return FetchRecord(url=url, status=200, body=self.body, final_url=url)


def test_cache_hit_skips_refetch(tmp_path, make_request):
    req = make_request("https://example.test/p", cache_mode="read_write")
    body = (b"<html><head><title>T</title></head><body>"
            b"<p>cache me, this sentence is long enough to clear the content "
            b"gate.</p></body></html>")
    fetch = CountingFetch(body)
    cache = DiskCachePort(tmp_path / "c")
    try:
        first = _run(req, fetch_port=fetch, cache_port=cache)
        second = _run(req, fetch_port=fetch, cache_port=cache)
    finally:
        cache.close()
    assert fetch.n == 1
    assert first.status == second.status == "ok"
    assert first.fields == second.fields


def test_hit_only_miss_is_error(tmp_path, make_request):
    req = make_request("https://example.test/absent", cache_mode="hit_only")
    fetch = CountingFetch(b"<html><body>x</body></html>")
    cache = DiskCachePort(tmp_path / "c")
    try:
        result = _run(req, fetch_port=fetch, cache_port=cache)
    finally:
        cache.close()
    assert result.status == "error"
    assert fetch.n == 0
