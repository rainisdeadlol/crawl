"""DNS-rebinding SSRF: live lanes must resolve hostnames before deciding.

RFC 2606 reserved names (.test/.invalid/.example) never resolve, so they stay
usable as offline fixture hosts. Every other hostname is resolved, which is
what catches wildcard-DNS names such as 127.0.0.1.nip.io.
"""
from __future__ import annotations

import asyncio
import socket

import pytest

import crawl.adapters.http as http_adapter
import crawl.net
from crawl.api import crawl as api_crawl
from crawl.net import is_public_host, is_public_url
from crawl.ports import PortError
from crawl.schema import CrawlRequest


def _loopback_getaddrinfo(host, port, *args, **kwargs):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))]


def test_is_public_url_rejects_wildcard_dns_loopback(monkeypatch):
    monkeypatch.setattr(crawl.net.socket, "getaddrinfo", _loopback_getaddrinfo)
    assert is_public_url("http://127.0.0.1.nip.io/") is False


def test_http_lane_rejects_wildcard_dns_loopback(monkeypatch):
    monkeypatch.setattr(crawl.net.socket, "getaddrinfo", _loopback_getaddrinfo)
    with pytest.raises(PortError, match="non-public address"):
        http_adapter.HttpFetchPort()._guard("http://127.0.0.1.nip.io/")


def test_crawl_refuses_hostname_resolving_to_loopback(monkeypatch):
    calls = []

    def _blocked_client(*args, **kwargs):
        calls.append("client-built")
        raise PortError("fetch started for a loopback-resolving host")

    # Resolution lives in the SSRF authority, so that is the namespace the
    # http adapter delegates to; no client may be built once DNS says loopback.
    monkeypatch.setattr(crawl.net.socket, "getaddrinfo", _loopback_getaddrinfo)
    monkeypatch.setattr(http_adapter, "_new_client", _blocked_client)

    request = CrawlRequest(
        schema_version=1,
        url="http://example.com/ssrf-probe",
        request_id="ssrf-1",
        cache_mode="bypass",
    )
    result = asyncio.run(api_crawl(request))

    assert result.status == "error"
    assert any(
        "non-public address blocked" in error for error in result.errors
    ), result.errors
    assert calls == [], calls


def test_archive_lane_resolves_dns(monkeypatch):
    from crawl.adapters import archive

    monkeypatch.setattr(crawl.net.socket, "getaddrinfo", _loopback_getaddrinfo)
    assert archive._is_local("127.0.0.1.nip.io") is True


@pytest.mark.parametrize(
    "name", ["fixture.test", "news.example.test", "host.invalid", "name.example"]
)
def test_reserved_names_are_public_without_dns(monkeypatch, name):
    def _fail(*args, **kwargs):
        raise AssertionError(f"reserved name {name} must not be resolved")

    monkeypatch.setattr(crawl.net.socket, "getaddrinfo", _fail)
    assert is_public_host(name, resolve=True) is True
    assert is_public_url(f"https://{name}/fixture") is True
    assert crawl.net.dns_lookup_failed(name) is False


def test_dns_lookup_failed_rejects_literals_and_accepts_empty_answers(monkeypatch):
    assert crawl.net.dns_lookup_failed("127.0.0.1") is False
    monkeypatch.setattr(crawl.net.socket, "getaddrinfo", lambda *a, **k: [])
    assert crawl.net.dns_lookup_failed("empty.test.org") is True


def test_http_lane_allows_hostname_resolving_to_public_address(monkeypatch):
    def _public_getaddrinfo(host, port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 0))]

    monkeypatch.setattr(crawl.net.socket, "getaddrinfo", _public_getaddrinfo)
    assert is_public_url("http://example.com/") is True
    http_adapter.HttpFetchPort()._guard("http://example.com/")


def test_unresolvable_hostname_is_blocked_by_live_lane(monkeypatch):
    def _gaierror(host, port, *args, **kwargs):
        raise socket.gaierror("no such host")

    monkeypatch.setattr(crawl.net.socket, "getaddrinfo", _gaierror)
    assert is_public_url("http://unresolvable.example.org/") is False
    with pytest.raises(PortError, match="DNS lookup failed"):
        http_adapter.HttpFetchPort()._guard("http://unresolvable.example.org/")


def test_allow_local_fixture_still_permits_local_literals():
    http_adapter.HttpFetchPort(allow_local_fixture=True)._guard(
        "http://127.0.0.1:8080/fixture"
    )
    with pytest.raises(PortError):
        http_adapter.HttpFetchPort()._guard("http://127.0.0.1:8080/fixture")


def test_nat64_tunnel_literal_embedding_loopback_is_not_public():
    # 64:ff9b::/96 embeds an IPv4 address in its last 32 bits. Python's
    # ipaddress has no unwrap property for NAT64 and reads the prefix as
    # global, so a literal pointing at loopback passes is_global. The guard
    # must unwrap the tunnel and decide on the embedded address (steal:
    # obscura's SSRF deny-set; mapped/6to4/Teredo are already handled by
    # ipaddress itself, probed 2026-12-27).
    assert is_public_host("64:ff9b::7f00:1", resolve=False) is False
    assert is_public_host("64:ff9b::a9fe:a9fe", resolve=False) is False  # a9fe:a9fe = AWS metadata link-local
    assert is_public_host("64:ff9b::0808:0808", resolve=False) is True


def test_nat64_literal_is_rejected_by_the_http_lane():
    with pytest.raises(PortError):
        http_adapter.HttpFetchPort()._guard("http://[64:ff9b::7f00:1]/admin")
