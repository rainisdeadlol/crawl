"""Public retry pass contract."""

from __future__ import annotations

import asyncio

from crawl import api
from crawl.schema import CrawlRequest, CrawlResult, error_result


def _request(retry_on_error: bool) -> CrawlRequest:
    return CrawlRequest(
        schema_version=1,
        url="https://example.test/article",
        request_id="retry-probe",
        cache_mode="bypass",
        retry_on_error=retry_on_error,
    )


def _ok(request: CrawlRequest, text: str) -> CrawlResult:
    return CrawlResult(
        request.schema_version,
        request.request_id,
        request.url,
        "ok",
        {"text": text},
        [],
    )


def test_crawl_retries_error_result_when_enabled(monkeypatch):
    calls = []

    async def fake_run(request, ctx, scope, shared_limiters=None):
        calls.append(request)
        if len(calls) == 1:
            return error_result(request, ["HTTP 403"])
        return _ok(request, "A full article body.")

    monkeypatch.setattr(api, "run", fake_run)
    result = asyncio.run(api.crawl(_request(True)))

    assert len(calls) == 2
    assert result.status == "ok"
    assert result.fields["text"] == "A full article body."
    assert result.fields["attempts"] == 2


def test_crawl_retries_empty_text_result_when_enabled(monkeypatch):
    calls = []

    async def fake_run(request, ctx, scope, shared_limiters=None):
        calls.append(request)
        if len(calls) == 1:
            return _ok(request, "")
        return _ok(request, "A full article body.")

    monkeypatch.setattr(api, "run", fake_run)
    result = asyncio.run(api.crawl(_request(True)))

    assert len(calls) == 2
    assert result.fields["text"] == "A full article body."


def test_crawl_does_not_retry_when_disabled(monkeypatch):
    calls = []

    async def fake_run(request, ctx, scope, shared_limiters=None):
        calls.append(request)
        return error_result(request, ["HTTP 403"])

    monkeypatch.setattr(api, "run", fake_run)
    result = asyncio.run(api.crawl(_request(False)))

    assert len(calls) == 1
    assert result.status == "error"
    assert result.fields.get("attempts") == 1
