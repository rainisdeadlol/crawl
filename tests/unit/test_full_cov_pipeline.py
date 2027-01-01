"""Behavioral coverage for pipeline recovery, cache hardening and enrichment.

Every test drives ``pipeline.run`` with an injected fetch port and monkeypatched
fallback ports, then asserts the user-visible result contract: archived labels,
error rows, cache replay, and graceful degradation of optional enrichers.
"""
from __future__ import annotations

import asyncio
import os
import stat
from pathlib import Path

import pytest

from crawl import pipeline
from crawl.ports import ExtractRecord, FetchPort, FetchRecord, PortError
from crawl.resources import resource_scope
from crawl.state import CrawlContext

URL = "https://example.test/page"
GONE = "https://example.test/gone"

LIVE_HTML = (
    b"<html><head><title>Fixture page</title></head><body>"
    b"<h1>Fixture</h1>"
    b"<p>This is the static body of the fixture page, carrying enough real "
    b"prose for the content policy to accept it without any browser involved "
    b"in the extraction step at all.</p>"
    b'<img src="/photo.jpg" alt="fixture photo">'
    b"</body></html>"
)

CC_HTML = (
    b"<html><head><title>Common Crawl capture</title></head><body>"
    b"<p>This paragraph is the body of a Common Crawl capture, holding enough "
    b"real prose for the content gate to accept it as page content.</p>"
    b"</body></html>"
)

FIRECRAWL_TEXT = (
    "Firecrawl returned the full rendered body of this page: a much longer "
    "rendered document with every section, navigation item and footer block "
    "included, far more text than the static extractor could pull from the "
    "raw source alone. " * 4
)


class _StaticFetch(FetchPort):
    def __init__(self, body: bytes, status: int = 200, final_url: str | None = None) -> None:
        self.body = body
        self.status = status
        self.final_url = final_url
        self.calls: list[str] = []

    async def fetch(self, url: str) -> FetchRecord:
        self.calls.append(url)
        return FetchRecord(
            url=url, status=self.status, body=self.body,
            final_url=self.final_url or url,
        )


class _DeadFetch(FetchPort):
    async def fetch(self, url: str) -> FetchRecord:
        raise PortError(f"origin refused {url}")


def _run(request, fetch_port, **kwargs):
    async def go():
        async with resource_scope(request.request_id) as scope:
            ctx = CrawlContext(request_id=request.request_id)
            return await pipeline.run(
                request, ctx, scope, fetch_port=fetch_port, **kwargs
            )

    return asyncio.run(go())


def _refuses(name: str):
    async def fail(url: str, *, timeout: float = 20.0) -> tuple[FetchRecord, str]:
        raise PortError(f"{name}: no snapshot")

    return fail


def test_shipped_page_type_sniffs_pdf_magic():
    # a PDF behind a non-.pdf URL (arxiv.org/pdf/...) is extracted as a PDF by
    # dispatch, so the label must say pdf too
    assert pipeline._shipped_page_type("static", b"%PDF-1.5\n1 0 obj") == "pdf"
    assert pipeline._shipped_page_type("static", b"<html><body>x</body></html>") == "static"
    assert pipeline._shipped_page_type("pdf", b"") == "pdf"
    assert pipeline._shipped_page_type("image", b"%PDF-1.5") == "image"


def test_loose_cache_dir_is_locked_private_and_still_replays(
    make_request, monkeypatch, tmp_path
):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    cache_dir.chmod(0o777)
    monkeypatch.setenv("CRAWL_CACHE_DIR", str(cache_dir))

    first = _run(make_request(URL, cache_mode="read_write"), _StaticFetch(LIVE_HTML))
    assert first.status == "ok"

    mode = stat.S_IMODE(cache_dir.stat().st_mode)
    assert mode == 0o700, f"world-accessible cache dir would trust planted rows: {oct(mode)}"

    # The hardened dir must still hold a row: a hit_only replay must not reach
    # the origin at all, or the security fix broke caching.
    class MustNotFetch(_StaticFetch):
        async def fetch(self, url: str) -> FetchRecord:
            raise AssertionError(f"origin called on a cache hit for {url}")

    replay = _run(
        make_request(URL, request_id="req-2", cache_mode="hit_only"),
        MustNotFetch(LIVE_HTML),
    )
    assert replay.status == "ok"
    assert replay.fields["text"] == first.fields["text"]


def test_cache_dir_owned_by_another_user_is_refused_untouched(
    make_request, monkeypatch, tmp_path
):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    cache_dir.chmod(0o777)
    monkeypatch.setenv("CRAWL_CACHE_DIR", str(cache_dir))
    monkeypatch.setattr(os, "getuid", lambda: 999_999)

    with pytest.raises(PortError, match="cache dir owned by another user"):
        _run(make_request(URL, cache_mode="read_write"), _StaticFetch(LIVE_HTML))

    # Refusing must not mean chmodding someone else's directory.
    assert stat.S_IMODE(cache_dir.stat().st_mode) == 0o777


def test_archive_today_failure_returns_a_shaped_error_row(make_request, monkeypatch):
    monkeypatch.setenv("CRAWL_ARCHIVE_TODAY", "1")
    monkeypatch.setattr(pipeline, "wayback_fetch", _refuses("wayback"))
    monkeypatch.setattr(pipeline, "memgator_fetch", _refuses("memgator"))

    attempts: list[str] = []

    async def archive_today_down(url: str, *, timeout: float = 15.0):
        attempts.append(url)
        raise PortError("archive.today: no snapshot")

    monkeypatch.setattr(pipeline, "archive_today_fetch", archive_today_down)

    request = make_request(GONE, cache_mode="bypass")
    result = _run(request, _DeadFetch())
    assert result.status == "error"
    assert result.errors == [f"origin refused {GONE}"]
    assert result.fields == {}
    assert attempts == [GONE], "archive.today ladder arm never fired"


def test_commoncrawl_replay_is_used_and_labeled(make_request, monkeypatch):
    monkeypatch.setenv("CRAWL_CC_REPLAY", "1")
    monkeypatch.delenv("CRAWL_ARCHIVE_TODAY", raising=False)
    monkeypatch.delenv("CRAWL_ARCHIVE", raising=False)
    monkeypatch.setattr(pipeline, "wayback_fetch", _refuses("wayback"))
    monkeypatch.setattr(pipeline, "memgator_fetch", _refuses("memgator"))

    async def commoncrawl_hit(url: str, *, timeout: float = 20.0):
        return FetchRecord(url=url, status=200, body=CC_HTML, final_url=url), (
            "20240101120000"
        )

    monkeypatch.setattr(pipeline, "commoncrawl_fetch", commoncrawl_hit)

    result = _run(make_request(GONE, cache_mode="bypass"), _DeadFetch())
    assert result.status == "ok"
    assert result.fields["archived"] is True
    assert result.fields["archive_source"] == "commoncrawl"
    assert result.fields["archive_timestamp"] == "20240101120000"
    assert "Common Crawl capture" in result.fields["text"]


def test_commoncrawl_outage_degrades_to_an_error_row(make_request, monkeypatch):
    monkeypatch.setenv("CRAWL_CC_REPLAY", "1")
    monkeypatch.setattr(pipeline, "wayback_fetch", _refuses("wayback"))
    monkeypatch.setattr(pipeline, "memgator_fetch", _refuses("memgator"))

    attempts: list[str] = []

    async def commoncrawl_down(url: str, *, timeout: float = 20.0):
        attempts.append(url)
        raise PortError("commoncrawl: no capture")

    monkeypatch.setattr(pipeline, "commoncrawl_fetch", commoncrawl_down)

    result = _run(make_request(GONE, cache_mode="bypass"), _DeadFetch())
    assert result.status == "error"
    assert result.errors == [f"origin refused {GONE}"]
    assert attempts == [GONE]


def test_firecrawl_longer_body_wins_and_static_fields_survive(
    make_request, monkeypatch
):
    monkeypatch.setenv("CRAWL_FIRECRAWL", "1")

    scraped_urls: list[str] = []

    class FakeFirecrawl:
        def __init__(self, **kwargs) -> None:
            assert kwargs["timeout"] <= 6.0

        def scrape(self, url: str) -> ExtractRecord:
            scraped_urls.append(url)
            return ExtractRecord(
                title="Firecrawl title",
                text=FIRECRAWL_TEXT,
                markdown=FIRECRAWL_TEXT,
                fields={"links": ["https://other.test/doc"], "status_code": 200},
            )

    monkeypatch.setattr(pipeline, "FirecrawlPort", FakeFirecrawl)

    fetch = _StaticFetch(LIVE_HTML)
    result = _run(make_request(URL, cache_mode="bypass"), fetch)
    assert result.status == "ok"
    assert scraped_urls == [URL]
    assert result.fields["text"] == FIRECRAWL_TEXT
    # Firecrawl owns the fields it already computed; the static extractor's
    # enrichment surface must ride along instead of being dropped.
    assert result.fields["links"] == ["https://other.test/doc"]
    assert result.fields["images"] == ["https://example.test/photo.jpg"]
    assert result.fields["page_type"] == "static"


def test_firecrawl_outage_keeps_the_static_extract(make_request, monkeypatch):
    monkeypatch.setenv("CRAWL_FIRECRAWL", "1")

    class DownFirecrawl:
        def __init__(self, **kwargs) -> None:
            pass

        def scrape(self, url: str) -> ExtractRecord:
            raise PortError(f"firecrawl dock unreachable at {url}")

    monkeypatch.setattr(pipeline, "FirecrawlPort", DownFirecrawl)

    result = _run(make_request(URL, cache_mode="bypass"), _StaticFetch(LIVE_HTML))
    assert result.status == "ok"
    assert "static body of the fixture page" in result.fields["text"]
    assert FIRECRAWL_TEXT not in result.fields["text"]
    assert result.fields["images"] == ["https://example.test/photo.jpg"]


def test_social_lane_routes_on_the_request_url_not_the_redirect(make_request):
    # TikTok redirects to a URL carrying a query string, and the route table
    # rejects queries by design. Keying the lane on the final URL silently
    # skipped it (found by live dogfood), so the request URL is the key.
    url = "https://www.tiktok.com/@tiktok"
    fetch = _StaticFetch(LIVE_HTML, final_url=url + "?lang=en")
    result = _run(make_request(url, cache_mode="bypass"), fetch)
    assert result.status == "ok"
    assert "social_profile" in result.fields


SOCIAL_FIXTURES = Path(__file__).resolve().parents[2] / "crawl" / "fixtures" / "social_profile"


class _ByUrlFetch(FetchPort):
    def __init__(self, responses: dict[str, tuple[int, bytes]], default: bytes) -> None:
        self.responses = responses
        self.default = default
        self.calls: list[str] = []

    async def fetch(self, url: str) -> FetchRecord:
        self.calls.append(url)
        status, body = self.responses.get(url, (200, self.default))
        return FetchRecord(url=url, status=status, body=body, final_url=url)


def test_social_row_rescues_an_unusable_page(make_request):
    # The generic extractor has nothing usable but the social lane does: the
    # row is the content, so the page must not come back as an error.
    url = "https://github.com/user-india"
    fetch = _ByUrlFetch(
        {
            "https://api.github.com/rate_limit": (
                200, (SOCIAL_FIXTURES / "github_rate_limit.json").read_bytes(),
            ),
            "https://api.github.com/users/user-india": (
                200, (SOCIAL_FIXTURES / "github_user-india.json").read_bytes(),
            ),
        },
        default=b"<html><body><p>hi</p></body></html>",
    )
    result = _run(make_request(url, cache_mode="bypass"), fetch)
    assert result.status == "ok"
    assert result.fields["social_profile"]["outcome"] == "ok"


def test_error_row_keeps_the_social_row(make_request):
    # A failed lane row still ships on the error row, so a blocked platform
    # is debuggable from the result alone.
    url = "https://www.tiktok.com/@tiktok"
    result = _run(
        make_request(url, cache_mode="bypass"),
        _StaticFetch(b"<html><body><p>hi</p></body></html>"),
    )
    assert result.status == "error"
    assert result.fields["social_profile"]["outcome"] != "ok"


CHALLENGE_HTML = (
    b"<html><head><title>Just a moment...</title></head><body>"
    b'<div id="challenge-platform">Checking your browser before accessing the site.</div>'
    b"</body></html>"
)


def test_challenge_403_goes_through_the_render_lane(make_request, monkeypatch):
    rendered = (
        "<html><head><title>Solved</title></head><body><p>"
        + "the real article body " * 120
        + "</p></body></html>"
    )
    calls = []

    async def fake_render(url, **kwargs):
        calls.append(url)
        return rendered

    monkeypatch.setattr(pipeline, "render_html", fake_render)
    result = _run(
        make_request(URL, cache_mode="bypass"),
        _StaticFetch(CHALLENGE_HTML, status=403),
    )

    assert calls == [URL]
    assert result.status == "ok"
    assert "the real article body" in result.fields["text"]


def test_a_plain_403_tries_the_render_once(make_request, monkeypatch):
    calls = []

    async def fake_render(url, **kwargs):
        calls.append(url)
        raise RuntimeError("browser could not launch")

    monkeypatch.setattr(pipeline, "render_html", fake_render)
    result = _run(
        make_request(URL, cache_mode="bypass"),
        _StaticFetch(b"<html><body>denied</body></html>", status=403),
    )

    # The wall gets one render attempt; a failed render keeps the 403.
    assert result.status == "error"
    assert "HTTP 403" in result.errors[0]
    assert calls == [URL]


def test_a_200_carried_challenge_goes_through_the_render_lane(make_request, monkeypatch):
    from crawl.adapters.extract import TrafilaturaExtractPort
    from crawl.adapters.flaresolverr import is_challenge
    from crawl.pipeline import _looks_like_js_shell

    body = (
        Path(__file__).resolve().parents[2] / "crawl" / "fixtures" / "anubis_challenge.html"
    ).read_bytes()
    text = TrafilaturaExtractPort().extract(body, URL).text
    # The captured Anubis body passes every other heuristic, so only the
    # is_challenge branch can trigger the render here.
    assert is_challenge(body)
    assert not _looks_like_js_shell(body, text)

    rendered = ExtractRecord(
        title="Solved",
        text="the real article body " * 120,
        markdown="the real article body",
    )
    calls = []

    async def fake_render(url, extracted, deadline, scope, allow_local, launcher=None):
        calls.append(url)
        return rendered

    monkeypatch.setattr(pipeline, "_render_fallback", fake_render)
    result = _run(make_request(URL, cache_mode="bypass"), _StaticFetch(body))

    assert calls == [URL]
    assert "the real article body" in result.fields["text"]


def test_a_render_of_the_same_wall_keeps_the_403(make_request, monkeypatch):
    async def fake_render(url, **kwargs):
        return "<html><body>denied</body></html>"

    monkeypatch.setattr(pipeline, "render_html", fake_render)
    result = _run(
        make_request(URL, cache_mode="bypass"),
        _StaticFetch(b"<html><body>denied</body></html>", status=403),
    )

    assert result.status == "error"
    assert "HTTP 403" in result.errors[0]


_PPUA_CHALLENGE_COPY = (
    b"<!DOCTYPE html><html><head><title>perspectives.pp.ua</title></head><body>"
    b"perspectives.pp.ua\nPerforming security verification\n"
    b"This website uses a security service to protect against malicious bots. "
    b"This page is displayed while the website verifies you are not a bot."
    b"</body></html>"
)


def test_a_bigger_rendered_challenge_is_not_adopted_as_content(make_request, monkeypatch):
    # Measured 2026-12-28 (TRACE v6 dec-18): the render of a 200-carried
    # Cloudflare managed challenge comes back as the SAME wall with more
    # bytes, and the size-only adoption rule then shipped 23 rows of
    # challenge copy as successful content.
    bigger_challenge = _PPUA_CHALLENGE_COPY + b"<div>more wall chrome</div>" * 40

    async def fake_render(url, **kwargs):
        return bigger_challenge.decode("utf-8")

    monkeypatch.setattr(pipeline, "render_html", fake_render)
    result = _run(make_request(URL, cache_mode="bypass"), _StaticFetch(_PPUA_CHALLENGE_COPY))

    assert result.status == "error"
    assert "security verification" not in str(result.fields.get("text") or "")


def test_a_challenge_body_on_a_structured_url_is_still_a_wall(make_request, monkeypatch):
    # Challenger r3 F1 (2026-12-28): the unusable-content gate exempts
    # structured-classified rows wholesale, so the same 200-carried
    # Cloudflare challenge body on an api.* hostname shipped 193 chars of
    # wall copy as status ok. The challenge check must apply to every lane.
    result = _run(
        make_request("https://api.example.test/v1/data", cache_mode="bypass"),
        _StaticFetch(_PPUA_CHALLENGE_COPY),
    )

    assert result.status == "error"
    assert "security verification" not in str(result.fields.get("text") or "")


async def _no_render(url, **kwargs):
    return "<html><body>denied</body></html>"


def _stub_providers(monkeypatch):
    calls = []
    for module in (pipeline.keenable_api, pipeline.bing_news_api, pipeline.firecrawl_keyless_api):
        monkeypatch.setattr(module, "fetch_text", lambda *a, **k: calls.append(a) or None)
    for name in ("CRAWL_KEENABLE_PUBLIC", "CRAWL_BING_NEWS_SNIPPET", "CRAWL_FIRECRAWL_KEYLESS"):
        monkeypatch.setenv(name, "1")
    monkeypatch.setenv("CRAWL_FRESH_ONLY", "1")
    monkeypatch.setattr(pipeline, "render_html", _no_render)
    return calls


def test_standard_consent_never_calls_a_provider(make_request, monkeypatch):
    calls = _stub_providers(monkeypatch)
    # Provider switches on, but consent is standard: nothing leaves the box.
    result = _run(
        make_request(URL, cache_mode="bypass"),
        _StaticFetch(b"<html><body>denied</body></html>", status=403),
    )

    assert result.status == "error"
    assert calls == []


def test_enhanced_consent_calls_a_provider(make_request, monkeypatch):
    calls = _stub_providers(monkeypatch)
    _run(
        make_request(URL, cache_mode="bypass", consent="enhanced"),
        _StaticFetch(b"<html><body>denied</body></html>", status=403),
    )

    assert calls


def test_a_script_shell_text_goes_through_the_render_lane(make_request, monkeypatch):
    shell_text = (
        "window.awsWafCookieDomainList = []; window.gokuProps = {}; " + "furniture " * 140
    )
    rendered = ExtractRecord(
        title="Solved", text="the real article body " * 120, markdown=""
    )
    calls = []

    async def fake_render(url, extracted, deadline, scope, allow_local, launcher=None):
        calls.append(url)
        return rendered

    monkeypatch.setattr(pipeline, "_render_fallback", fake_render)
    result = _run(make_request(URL, cache_mode="bypass"), _StaticFetch(shell_text.encode()))

    assert calls == [URL]
    assert "the real article body" in result.fields["text"]
