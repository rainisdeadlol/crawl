"""S0 regression guards: SSRF aliases and request_id path traversal."""

import asyncio

import pytest

from crawl.net import is_public_host
from crawl.schema import CrawlRequest


@pytest.mark.parametrize("host", [
    "127.0.0.1", "0x7f000001", "0177.0.0.1", "127.1", "2130706433",
    "localhost", "localhost.", "0", "0xffffffff", "0.0.0.0", "::1",
    "169.254.169.254", "10.0.0.1", "100.64.0.1",
])
def test_private_alias_literals_are_blocked(host):
    assert is_public_host(host, resolve=False) is False, host


@pytest.mark.parametrize("host", ["8.8.8.8", "1.1.1.1", "example.com"])
def test_public_hosts_pass_offline_check(host):
    assert is_public_host(host, resolve=False) is True, host


@pytest.mark.parametrize("bad", [
    "/etc/cron.d/evil", "..", "../x", "a/b", "a\\b", "a" * 129,
])
def test_request_id_cannot_escape_the_log_dir(bad):
    with pytest.raises(ValueError):
        CrawlRequest(schema_version=1, url="https://example.com", request_id=bad)


def test_safe_request_id_accepted():
    req = CrawlRequest(
        schema_version=1, url="https://example.com", request_id="run_1-a.b"
    )
    assert req.request_id == "run_1-a.b"


def test_challenge_needs_two_markers():
    from crawl.adapters.flaresolverr import is_challenge

    assert is_challenge(b"<p>Just a moment, loading the article</p>") is False
    assert is_challenge(b"cf-chl challenge-platform Checking your browser") is True


def test_frontier_rejects_private_seed_without_fixture_flag():
    from crawl.api import crawl_frontier

    async def go():
        return await crawl_frontier("http://127.0.0.1:9/sitemap.xml", max_urls=2)

    with pytest.raises(ValueError, match="public address"):
        asyncio.run(go())
