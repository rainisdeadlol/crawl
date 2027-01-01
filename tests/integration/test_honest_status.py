import asyncio

from _fakes import FakeFetchPort

from crawl import pipeline
from crawl.ports import FetchPort, FetchRecord, PortError
from crawl.resources import resource_scope
from crawl.schema import CrawlRequest
from crawl.state import CrawlContext

URL = "https://example.test/status"


def _run(req, fetch, **extra):
    async def go():
        async with resource_scope(req.request_id) as scope:
            ctx = CrawlContext(request_id=req.request_id)
            return await pipeline.run(req, ctx, scope, fetch_port=fetch, **extra)

    return asyncio.run(go())


def _request(url, status="ok"):
    return CrawlRequest(
        schema_version=1, url=url, request_id="r1",
        allow_local_fixture=True, cache_mode="bypass",
    )


def test_http_404_is_an_error(make_request):
    req = make_request(URL, cache_mode="bypass")
    fetch = FakeFetchPort({URL: b"<html><body>Not Found</body></html>"})
    # FakeFetchPort always returns 200; inject a 404 record directly.
    async def fetch_404(url):
        return FetchRecord(url=url, status=404, body=b"<html><body>Not Found</body></html>")

    fetch.fetch = fetch_404
    result = _run(req, fetch)
    assert result.status == "error"
    assert any("404" in e for e in result.errors)


def test_empty_body_is_an_error(make_request):
    req = make_request(URL, cache_mode="bypass")
    fetch = FakeFetchPort({URL: b""})
    result = _run(req, fetch)
    assert result.status == "error"
    assert any("empty" in e.lower() for e in result.errors)


def test_http_status_reaches_fields(make_request):
    req = make_request(URL, cache_mode="bypass")
    fetch = FakeFetchPort(
        {URL: b"<html><title>OK</title><body>The status endpoint returned a "
              b"healthy document for this fixture.</body></html>"}
    )
    result = _run(req, fetch)
    assert result.status == "ok"
    assert result.fields["http_status"] == 200


def test_origin_error_retains_status_in_message(make_request, monkeypatch):
    req = make_request(URL, cache_mode="bypass")

    class Failing(FetchPort):
        async def fetch(self, url):
            raise PortError("HTTP 500 for " + url)

    result = _run(req, Failing())
    assert result.status == "error"
    assert any("500" in e for e in result.errors)


def test_failed_render_is_reported(make_request, monkeypatch):
    from crawl.adapters import browser

    req = make_request(URL, cache_mode="bypass")
    shell = (b"<html><head><title>JS</title></head><body>"
             b"<p>Enable JS to see the dashboard content and live account figures.</p>"
             b"<script>go()</script></body></html>")

    def boom(*_args, **_kwargs):
        raise RuntimeError("browser missing")

    monkeypatch.setattr(browser, "render_html", boom)
    fetch = FakeFetchPort({URL: shell})
    result = _run(req, fetch)
    assert result.status == "ok"
    assert any("render" in key for key in result.fields)
