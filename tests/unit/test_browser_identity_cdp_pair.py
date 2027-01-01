"""Render identity: AutomationControlled + CDP UA metadata; HTTP platform hint.

Pins the measured-correct pair (launch flag + Network.setUserAgentOverride with
userAgentMetadata) and the request_shape platform-hint fix. The rejected
alternatives (--user-agent flag, new_context(user_agent=...)) are covered by the
absence assertions in the CDP payload test.
"""
from __future__ import annotations

import asyncio
from typing import Any, cast

import pytest

from crawl._internal import request_shape
from crawl.adapters import browser, http


def test_launcher_passes_disable_automation_controlled(monkeypatch):
    captured = {}

    class DeadProcess:
        # Above kernel pid_max, so kill_group's ESRCH path is exercised without
        # signalling a live process.
        pid = 1 << 30

        def poll(self):
            return 1

        def wait(self, timeout=None):
            return 1

    def fake_popen(argv, **kwargs):
        captured["argv"] = argv
        return DeadProcess()

    # Pin the launch shape, not the host: CI has no headless-shell installed
    # and start() would bail before building its argv.
    monkeypatch.setattr(browser, "chromium_path", lambda engine: "/fake/chrome")
    monkeypatch.setattr(browser.subprocess, "Popen", fake_popen)
    with pytest.raises(browser.BrowserError):
        asyncio.run(browser.BrowserLauncher("headless-shell").start())

    assert "--disable-blink-features=AutomationControlled" in captured["argv"]
    assert not any(arg.startswith("--user-agent") for arg in captured["argv"])


class _FakeCDP:
    def __init__(self):
        self.sent = []

    async def send(self, method, params):
        self.sent.append((method, params))


class _FakePage:
    async def goto(self, *args, **kwargs):
        pass

    async def evaluate(self, script, *args):
        pass

    async def wait_for_timeout(self, ms):
        pass

    async def content(self):
        return "<html><body>rendered</body></html>"


class _FakeContext:
    def __init__(self):
        self.cdp = _FakeCDP()
        self.init_scripts = []

    async def add_init_script(self, script):
        self.init_scripts.append(script)

    async def route(self, pattern, handler):
        self.routes = getattr(self, "routes", []) + [(pattern, handler)]

    async def new_page(self):
        return _FakePage()

    async def new_cdp_session(self, page):
        return self.cdp

    async def close(self):
        pass


class _FakeLauncher:
    def __init__(self):
        self.context = _FakeContext()

    async def new_context(self, **kwargs):
        assert kwargs == {}, "UA must not ride the context; UA-CH brands need CDP"
        return self.context


def test_render_html_overrides_ua_with_metadata_on_the_page():
    launcher = _FakeLauncher()
    asyncio.run(
        browser.render_html("https://example.com/x", launcher=cast(Any, launcher))
    )

    sends = launcher.context.cdp.sent
    assert [method for method, _ in sends] == ["Network.setUserAgentOverride"]
    params = sends[0][1]
    assert "HeadlessChrome" not in params["userAgent"]
    assert params["userAgentMetadata"]["platform"] == "Linux"
    assert not any(
        brand["brand"] == "HeadlessChrome"
        for brand in params["userAgentMetadata"]["brands"]
    )


class _FakeResponse:
    status_code = 200
    url = "https://www.seattletimes.com/"
    headers = {"content-type": "text/html", "content-length": "2"}

    async def aiter_content(self):
        yield b"ok"

    async def aclose(self):
        return None


class _RecordingClient:
    def __init__(self):
        self.get_calls = []

    async def get(self, url, headers=None, **kwargs):
        self.get_calls.append((url, headers))
        return _FakeResponse()


def _port_with(monkeypatch, client):
    monkeypatch.setattr(http, "_new_client", lambda *a, **k: client)
    return http.HttpFetchPort()


def test_seattletimes_linux_ua_override_gets_matching_platform_hint(monkeypatch):
    client = _RecordingClient()
    asyncio.run(_port_with(monkeypatch, client).fetch("https://www.seattletimes.com/"))

    url, headers = client.get_calls[0]
    assert url == "https://www.seattletimes.com/"
    assert headers["User-Agent"] == request_shape.BROWSER_UA
    assert headers["Sec-Ch-Ua-Platform"] == '"Linux"'


def test_bot_ua_override_is_not_paired_with_the_linux_platform_hint(monkeypatch):
    client = _RecordingClient()
    asyncio.run(_port_with(monkeypatch, client).fetch("https://mb.com.ph/x"))

    _, headers = client.get_calls[0]
    assert headers == {"User-Agent": "facebookexternalhit/1.1"}


def test_host_without_override_sends_no_extra_headers(monkeypatch):
    client = _RecordingClient()
    asyncio.run(_port_with(monkeypatch, client).fetch("https://example.test/x"))

    assert client.get_calls[0][1] is None
