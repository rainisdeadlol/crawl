"""Live forge archive route: one codeload GET. Skips when the host refuses.

Unit tests cover the lane offline; this is the only test that may touch the
network, and it follows the suite's skip-on-403 rule for hostile or
rate-limited egress.
"""
from __future__ import annotations

import asyncio

import pytest

from crawl.api import crawl as api_crawl
from crawl.schema import CrawlRequest

REPO_URL = "https://github.com/pallets/markupsafe"


def test_live_codeload_archive_is_one_complete_fetch(monkeypatch):
    monkeypatch.setenv("CRAWL_FORGE_ARCHIVE", "1")
    request = CrawlRequest(
        schema_version=1,
        url=REPO_URL,
        request_id="forge-live-1",
        cache_mode="bypass",
        deadline_s=30.0,
    )
    result = asyncio.run(api_crawl(request))

    if result.status == "error" and any("403" in error for error in result.errors):
        pytest.skip(f"forge archive endpoint refused the request: {result.errors}")

    assert result.status == "ok", result.errors
    assert result.fields["recovery_source"] == "forge_archive"
    assert result.fields["forge"] == "github"
    assert result.fields["repo"] == "pallets/markupsafe"
    assert result.fields["ref"] == "HEAD"
    assert result.fields["archive_sha"]
    assert len(result.fields["files"]) >= 40
    assert "## " in result.fields["text"]
    print(
        f"live archive sha={result.fields['archive_sha']} "
        f"files={len(result.fields['files'])} "
        f"text_chars={len(result.fields['text'])}"
    )
