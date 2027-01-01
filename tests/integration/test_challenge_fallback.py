import asyncio

import pytest
from _fakes import FakeFetchPort

from crawl import pipeline
from crawl.adapters.flaresolverr import FlareSolverrPort
from crawl.ports import FetchRecord, PortError
from crawl.resources import resource_scope
from crawl.state import CrawlContext


@pytest.fixture(autouse=True)
def _no_archive(monkeypatch):
    async def no_archive(url, *, timeout=20.0):
        raise PortError("wayback: no snapshot (test)")

    monkeypatch.setattr(pipeline, "wayback_fetch", no_archive)


CHALLENGE = (
    b"<html><head><title>Just a moment</title></head>"
    b"<body>cf-chl challenge-platform Checking your browser. "
    b"Security verification is in progress and this process is automatic. "
    b"Your browser will continue to the requested page once the check "
    b"finishes, and no action is needed from you. Please allow a moment for "
    b"the connection to be validated before the site loads.</body></html>"
)
SOLVED = (
    b"<html><head><title>Real Page</title></head>"
    b"<body><p>solved content here, the real page the challenge solver "
    b"delivered.</p></body></html>"
)


def _run(req, fetch):
    async def go():
        async with resource_scope(req.request_id) as scope:
            ctx = CrawlContext(request_id=req.request_id)
            return await pipeline.run(req, ctx, scope, fetch_port=fetch)

    return asyncio.run(go())


def test_challenge_solved_by_flaresolverr(make_request, monkeypatch):
    req = make_request("https://example.test/protected", cache_mode="bypass")
    fetch = FakeFetchPort({req.url: CHALLENGE})

    async def fake_solve(self, url):
        return FetchRecord(url=url, status=200, body=SOLVED, final_url=url)

    monkeypatch.setattr(FlareSolverrPort, "fetch", fake_solve)
    result = _run(req, fetch)
    assert result.status == "ok"
    assert "solved content here" in result.fields["text"]


def test_challenge_kept_when_flaresolverr_unreachable(make_request, monkeypatch):
    req = make_request("https://example.test/protected", cache_mode="bypass")
    fetch = FakeFetchPort({req.url: CHALLENGE})

    async def fail_solve(self, url):
        raise PortError("unreachable")

    monkeypatch.setattr(FlareSolverrPort, "fetch", fail_solve)
    result = _run(req, fetch)
    assert result.status == "error"
    assert "solved content here" not in result.fields.get("text", "")


def test_solver_timeout_bounded_by_request_deadline(make_request, monkeypatch):
    req = make_request("https://example.test/protected", cache_mode="bypass", deadline_s=7.0)
    fetch = FakeFetchPort({req.url: CHALLENGE})
    seen = {}

    async def capture(self, url):
        seen["timeout"] = self.timeout
        return FetchRecord(url=url, status=200, body=SOLVED, final_url=url)

    monkeypatch.setattr(FlareSolverrPort, "fetch", capture)
    _run(req, fetch)
    assert 6.5 <= seen["timeout"] <= 7.0, (
        "the solver must use the shared request budget, not a fresh 7s allowance"
    )
