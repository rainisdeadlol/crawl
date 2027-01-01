"""Router: CRAWL_FORGE_ARCHIVE gates the archive route. Offline, fixture only."""
from __future__ import annotations

import asyncio
from pathlib import Path

from _fakes import FakeFetchPort

from crawl import pipeline
from crawl._internal import forge_archive
from crawl.resources import resource_scope
from crawl.state import CrawlContext

FIXTURE = (
    Path(__file__).resolve().parents[2]
    / "crawl" / "fixtures" / "forge_archive" / "codeload-markupsafe-head.tar.gz"
)
REPO_URL = "https://github.com/pallets/markupsafe"
# A clean 200 origin body: the ladder returns it without touching the network.
ORIGIN = (
    b"<html><head><title>markupsafe</title></head><body>"
    b"<article>MarkupSafe escapes HTML for Jinja templates.</article>"
    b"</body></html>"
)


def _fixture_opener(request, timeout=None):
    return FIXTURE.open("rb")


def _source(**kw):
    return forge_archive.ForgeArchiveSource(budget=1, opener=_fixture_opener, **kw)


class _ExplodeFetch:
    """Origin stub that fails the test if the archive path ever falls through."""

    def __init__(self):
        self.calls: list[str] = []

    async def fetch(self, url: str):
        self.calls.append(url)
        raise AssertionError(f"origin fetch must not run for an archive row: {url}")


def _run(request, *, forge=None, fetch=None, cache=None):
    async def go():
        async with resource_scope(request.request_id) as scope:
            return await pipeline.run(
                request,
                CrawlContext(request_id=request.request_id),
                scope,
                fetch_port=fetch,
                forge_port=forge,
                cache_port=cache,
            )

    return asyncio.run(go())


def test_flag_zero_keeps_the_repo_url_on_the_origin_path(make_request, monkeypatch):
    monkeypatch.setenv("CRAWL_FORGE_ARCHIVE", "0")
    request = make_request(REPO_URL, request_id="forge-off", cache_mode="bypass")
    fetch = FakeFetchPort({REPO_URL: ORIGIN})

    result = _run(request, forge=_source(), fetch=fetch)

    assert result.status == "ok"
    assert "MarkupSafe escapes" in result.fields["text"]
    assert result.fields.get("recovery_source") != "forge_archive"
    assert "forge" not in result.fields


def test_archive_route_is_on_by_default(make_request, monkeypatch):
    monkeypatch.delenv("CRAWL_FORGE_ARCHIVE", raising=False)
    request = make_request(REPO_URL, request_id="forge-default", cache_mode="bypass")
    fetch = _ExplodeFetch()

    result = _run(request, forge=_source(), fetch=fetch)

    assert result.status == "ok"
    assert fetch.calls == []
    assert result.fields["recovery_source"] == "forge_archive"
    assert result.fields["forge"] == "github"


def test_single_file_urls_stay_on_the_origin_path(make_request, monkeypatch):
    monkeypatch.delenv("CRAWL_FORGE_ARCHIVE", raising=False)
    url = REPO_URL + "/blob/main/README.md"
    request = make_request(url, request_id="forge-blob", cache_mode="bypass")
    fetch = FakeFetchPort({url: ORIGIN})

    result = _run(request, forge=_source(), fetch=fetch)

    assert result.status == "ok"
    assert "MarkupSafe escapes" in result.fields["text"]
    assert result.fields.get("recovery_source") != "forge_archive"
    assert "forge" not in result.fields


def test_flag_on_routes_the_repo_url_through_one_archive(make_request, monkeypatch):
    monkeypatch.setenv("CRAWL_FORGE_ARCHIVE", "1")
    request = make_request(REPO_URL, request_id="forge-on", cache_mode="bypass")
    fetch = _ExplodeFetch()

    result = _run(request, forge=_source(), fetch=fetch)

    assert result.status == "ok"
    assert fetch.calls == []
    assert result.fields["recovery_source"] == "forge_archive"
    assert result.fields["forge"] == "github"
    assert result.fields["repo"] == "pallets/markupsafe"
    assert result.fields["ref"] == "HEAD"
    assert len(result.fields["files"]) == 47
    assert "## .devcontainer/devcontainer.json" in result.fields["text"]


def test_flag_on_leaves_non_repo_urls_on_the_origin_path(make_request, monkeypatch):
    monkeypatch.setenv("CRAWL_FORGE_ARCHIVE", "1")
    url = "https://example.com/article"
    request = make_request(url, request_id="forge-other", cache_mode="bypass")
    fetch = FakeFetchPort({url: ORIGIN})

    result = _run(request, forge=_source(), fetch=fetch)

    assert result.status == "ok"
    assert "forge" not in result.fields


def test_archive_refusal_falls_back_and_labels_the_limit(
    make_request, monkeypatch
):
    monkeypatch.setenv("CRAWL_FORGE_ARCHIVE", "1")
    request = make_request(REPO_URL, request_id="forge-fail", cache_mode="bypass")
    # Byte cap forces a PortError: the fallback reason rides the row.
    fetch = FakeFetchPort({REPO_URL: ORIGIN})

    result = _run(request, forge=_source(max_bytes=1024), fetch=fetch)

    assert result.status == "ok"
    assert "MarkupSafe escapes" in result.fields["text"]
    assert "byte cap" in result.fields["forge_archive_error"]
    assert result.fields.get("recovery_source") != "forge_archive"


def test_archive_and_fallback_failure_keep_both_errors(make_request, monkeypatch):
    monkeypatch.setenv("CRAWL_FORGE_ARCHIVE", "1")
    # The fallback origin fetch succeeds, but the page carries no usable text:
    # extraction is the later PortError that must not hide the archive reason.
    monkeypatch.setenv("CRAWL_KEENABLE_PUBLIC", "0")
    empty_page = b"<html><body></body></html>"
    request = make_request(REPO_URL, request_id="forge-both", cache_mode="bypass")

    result = _run(
        request,
        forge=_source(max_bytes=1024),
        fetch=FakeFetchPort({REPO_URL: empty_page}),
    )

    assert result.status == "error"
    joined = " ".join(result.errors)
    assert "byte cap" in joined
    assert "unusable content" in joined


def test_archive_rows_do_not_pollute_the_fetch_cache(make_request, monkeypatch, tmp_path):
    from crawl.adapters.cache import DiskCachePort

    monkeypatch.setenv("CRAWL_FORGE_ARCHIVE", "1")
    request = make_request(REPO_URL, request_id="forge-cache", cache_mode="read_write")
    cache = DiskCachePort(tmp_path)
    try:
        first = _run(request, forge=_source(), fetch=_ExplodeFetch(), cache=cache)
        second = _run(request, forge=_source(), fetch=_ExplodeFetch(), cache=cache)
        # The composed archive body must never sit under the origin URL key,
        # or a flag-off crawl would replay a page that was never fetched.
        assert cache.get(REPO_URL) is None
        assert cache.index_get(REPO_URL) is None
    finally:
        cache.close()

    assert first.status == second.status == "ok"
    assert first.fields == second.fields


def test_archive_flag_is_a_kill_switch_even_when_a_source_is_wired(
    make_request, monkeypatch
):
    monkeypatch.setenv("CRAWL_FORGE_ARCHIVE", "0")
    request = make_request(REPO_URL, request_id="forge-kill", cache_mode="bypass")

    result = _run(request, forge=_source(max_bytes=1), fetch=FakeFetchPort({REPO_URL: ORIGIN}))

    assert result.status == "ok"
    assert result.fields.get("recovery_source") != "forge_archive"
    assert "forge_archive_error" not in result.fields
