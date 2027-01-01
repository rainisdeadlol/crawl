import asyncio

from crawl import pipeline
from crawl.ports import FetchPort, FetchRecord, PortError
from crawl.resources import resource_scope
from crawl.state import CrawlContext

URL = "https://example.test/challenge"
CHALLENGE = b"<html><body><h1>Just a moment...</h1><p>cf-chl</p></body></html>"


class ChallengeFetch(FetchPort):
    async def fetch(self, url: str) -> FetchRecord:
        return FetchRecord(url=url, status=403, body=CHALLENGE, final_url=url)


def test_fallback_timeouts_shrink_with_remaining_budget(make_request, monkeypatch):
    monkeypatch.setenv("CRAWL_KEENABLE_PUBLIC", "0")
    monkeypatch.setenv("CRAWL_FIRECRAWL_KEYLESS", "0")
    monkeypatch.setenv("CRAWL_BING_NEWS_SNIPPET", "0")
    req = make_request(URL, deadline_s=0.4, cache_mode="bypass")
    observed: dict[str, float] = {}

    async def slow_solver(_record, _url, deadline_s):
        observed["solver"] = deadline_s
        await asyncio.sleep(0.25)
        return _record  # still a challenge

    async def recording_wayback(_url, timeout):
        observed["wayback"] = timeout
        raise PortError("no snapshot")

    monkeypatch.setattr(pipeline, "_solve_challenge", slow_solver)
    monkeypatch.setattr(pipeline, "wayback_fetch", recording_wayback)

    async def go():
        async with resource_scope(req.request_id) as scope:
            ctx = CrawlContext(request_id=req.request_id)
            return await pipeline.run(req, ctx, scope, fetch_port=ChallengeFetch())

    result = asyncio.run(go())
    assert result.status == "error"  # an unsolved interstitial is not a success
    assert 0.35 <= observed["solver"] <= 0.4
    assert observed["wayback"] <= 0.2, (
        f"the archive lane ignored the {0.4 - 0.25:.2f}s left in the request "
        f"budget and got {observed['wayback']}s"
    )


def test_fallback_chain_stops_when_budget_is_exhausted(make_request, monkeypatch):
    req = make_request(URL, deadline_s=0.05, cache_mode="bypass")
    calls: list[str] = []

    async def slow_solver(_record, _url, deadline_s):
        calls.append("solver")
        await asyncio.sleep(0.08)
        return _record

    async def wayback(_url, timeout):
        calls.append("wayback")
        raise PortError("no snapshot")

    monkeypatch.setattr(pipeline, "_solve_challenge", slow_solver)
    monkeypatch.setattr(pipeline, "wayback_fetch", wayback)

    async def go():
        async with resource_scope(req.request_id) as scope:
            ctx = CrawlContext(request_id=req.request_id)
            return await pipeline.run(req, ctx, scope, fetch_port=ChallengeFetch())

    result = asyncio.run(go())
    assert result.status == "error"
    assert "wayback" not in calls, "an expired request still entered the archive lane"


def test_fresh_only_run_skips_archive_lanes(make_request, monkeypatch):
    from crawl import pipeline
    from crawl.adapters import wayback_exact
    from crawl.ports import PortError

    monkeypatch.setenv("CRAWL_FRESH_ONLY", "1")
    monkeypatch.setenv("CRAWL_KEENABLE_PUBLIC", "0")
    called = []
    monkeypatch.setattr(wayback_exact, "fetch_capture", lambda *a, **k: called.append("cdx"))
    monkeypatch.setattr(pipeline, "wayback_fetch", lambda *a, **k: called.append("wayback"))
    monkeypatch.setattr(pipeline, "memgator_fetch", lambda *a, **k: called.append("memgator"))

    class FailedFetch:
        async def fetch(self, url):
            raise PortError("HTTP 403")

    req = make_request("https://example.com/fresh-only", cache_mode="bypass")
    async def go():
        async with resource_scope(req.request_id) as scope:
            return await pipeline.run(req, CrawlContext(request_id=req.request_id),
                                      scope, fetch_port=FailedFetch())
    result = asyncio.run(go())
    assert result.status == "error"
    assert called == []
