"""Browser render must reject a name that resolves to a private address."""
from __future__ import annotations

import asyncio
import socket
from types import SimpleNamespace

import pytest

from crawl import net
from crawl.adapters import browser
from crawl.ports import PortError


def _socket_stub(getaddrinfo):
    """Patch only net's socket reference, never the shared module."""
    return SimpleNamespace(
        AF_INET=socket.AF_INET,
        SOCK_STREAM=socket.SOCK_STREAM,
        inet_aton=socket.inet_aton,
        getaddrinfo=getaddrinfo,
    )


def test_render_html_refuses_dns_rebinding_before_launch(monkeypatch):
    def fake_getaddrinfo(host, port, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))]

    monkeypatch.setattr(net, "socket", _socket_stub(fake_getaddrinfo))

    def no_launch(*args, **kwargs):
        raise AssertionError("browser must not start for a private target")

    monkeypatch.setattr(browser, "BrowserLauncher", no_launch)

    with pytest.raises(PortError, match="private|public|local"):
        asyncio.run(browser.render_html("http://rebind.example.org/article"))


def test_render_html_allows_reserved_fixture_name(monkeypatch):
    def no_resolve(*args, **kwargs):
        raise AssertionError("reserved name must skip DNS")

    monkeypatch.setattr(net, "socket", _socket_stub(no_resolve))

    def no_launch(*args, **kwargs):
        raise AssertionError("browser started")

    monkeypatch.setattr(browser, "BrowserLauncher", no_launch)

    with pytest.raises(AssertionError, match="browser started"):
        asyncio.run(browser.render_html("http://fixture.test/article"))
