"""TTL DNS cache on the SSRF guard: hit, expiry, and the failure path.

The guard resolves on every request and every redirect hop, so a frontier of
600 URLs over 36 hosts pays 600 lookups. A caller-owned 300s dict cuts that
to one lookup per host. Failures are never cached: an NXDOMAIN during a
transient resolver outage must be retried, not pinned for five minutes.
"""
from __future__ import annotations

import socket

import pytest

import crawl.net as net
from crawl.adapters.http import HttpFetchPort
from crawl.ports import PortError


def _public_getaddrinfo(calls):
    def resolver(host, port, *args, **kwargs):
        calls.append(host)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]

    return resolver


def test_guard_resolves_each_host_once_per_ttl(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(net.socket, "getaddrinfo", _public_getaddrinfo(calls))
    cache: dict = {}
    port = HttpFetchPort(dns_cache=cache)

    port._guard("http://one.crawl.example.org/path/0")
    port._guard("http://one.crawl.example.org/path/1")
    port._guard("http://one.crawl.example.org/path/2")

    assert calls == ["one.crawl.example.org"], calls
    assert set(cache) == {"one.crawl.example.org"}


def test_expired_entry_is_re_resolved(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(net.socket, "getaddrinfo", _public_getaddrinfo(calls))
    import time

    cache = {"one.crawl.example.org": (time.monotonic() - 1, ("93.184.216.34",))}
    port = HttpFetchPort(dns_cache=cache)

    port._guard("http://one.crawl.example.org/")

    assert calls == ["one.crawl.example.org"], calls
    expires_at, _ = cache["one.crawl.example.org"]
    assert expires_at > time.monotonic()


def test_resolver_still_answers_after_cache_clear(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(net.socket, "getaddrinfo", _public_getaddrinfo(calls))
    cache: dict = {}
    port = HttpFetchPort(dns_cache=cache)

    port._guard("http://one.crawl.example.org/first")
    cache.clear()
    port._guard("http://one.crawl.example.org/second")

    assert calls == ["one.crawl.example.org", "one.crawl.example.org"], calls
    assert set(cache) == {"one.crawl.example.org"}


def test_dns_failures_are_never_cached(monkeypatch):
    calls: list[str] = []

    def failing(host, port, *args, **kwargs):
        calls.append(host)
        raise socket.gaierror("no such host")

    monkeypatch.setattr(net.socket, "getaddrinfo", failing)
    cache: dict = {}
    port = HttpFetchPort(dns_cache=cache)

    with pytest.raises(PortError, match="DNS lookup failed"):
        port._guard("http://gone.crawl.example.org/")
    with pytest.raises(PortError, match="DNS lookup failed"):
        port._guard("http://gone.crawl.example.org/")

    # Two guard calls, two lookups each: the failed answer was not pinned.
    assert calls == ["gone.crawl.example.org", "gone.crawl.example.org", "gone.crawl.example.org", "gone.crawl.example.org"], calls
    assert cache == {}


def test_cached_public_answer_stays_allowed_and_rebinding_is_caught_after_expiry(
    monkeypatch,
):
    import time

    answers = {"address": "93.184.216.34"}

    def resolver(host, port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (answers["address"], 0))]

    monkeypatch.setattr(net.socket, "getaddrinfo", resolver)
    cache: dict = {}
    port = HttpFetchPort(dns_cache=cache)

    port._guard("http://rebind.crawl.example.org/")
    answers["address"] = "127.0.0.1"
    # The cached answer is stale by design for up to 300s; the guard acts on
    # what it resolved, and a rebound name is caught at the next expiry.
    port._guard("http://rebind.crawl.example.org/inside-ttl")
    with pytest.raises(PortError, match="non-public address"):
        cache["rebind.crawl.example.org"] = (time.monotonic() - 1, ("93.184.216.34",))
        port._guard("http://rebind.crawl.example.org/after-ttl")


def test_dns_lookup_failed_reuses_the_same_cache(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(net.socket, "getaddrinfo", _public_getaddrinfo(calls))
    cache: dict = {}

    assert net.is_public_host("one.crawl.example.org", cache=cache) is True
    assert net.dns_lookup_failed("one.crawl.example.org", cache=cache) is False

    assert calls == ["one.crawl.example.org"], calls