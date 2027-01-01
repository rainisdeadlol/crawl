"""Desktop CDP lane: env gate, CDP client loop, and pipeline wiring."""
import asyncio
import json

import pytest

import crawl.pipeline as pipeline
from crawl.adapters.desktop_cdp import _read_page, _Session, desktop_cdp_port
from crawl.ports import ExtractRecord, PortError

CHALLENGE = (
    "<html><body><p>Making sure you're not a bot</p>"
    "<script src='https://x.example/verify?provider=interstitial'></script>"
    "<div id='challenge-container'>" + "loading " * 200 + "</div></body></html>"
).encode()
REAL = b"<html><body><article><p>" + b"The opinion text. " * 40 + b"</p></article></body></html>"


def test_challenge_fixture_trips_the_gate():
    # the fixture must be what the pipeline sees as a challenge, or the
    # wiring tests below would pass for the wrong reason
    assert pipeline.is_challenge(CHALLENGE)


class FakeWS:
    def __init__(self, replies):
        self.replies = list(replies)
        self.sent = []

    async def send_str(self, payload):
        self.sent.append(json.loads(payload))

    async def recv(self):
        return json.dumps(self.replies.pop(0)).encode(), 1


def test_desktop_cdp_port_reads_env(monkeypatch):
    monkeypatch.delenv("CRAWL_DESKTOP_CDP", raising=False)
    assert desktop_cdp_port() is None
    monkeypatch.setenv("CRAWL_DESKTOP_CDP", "9333")
    assert desktop_cdp_port() == 9333
    monkeypatch.setenv("CRAWL_DESKTOP_CDP", "not-a-port")
    assert desktop_cdp_port() is None


def test_read_page_polls_until_complete():
    ws = FakeWS([
        {"id": 1, "result": {"result": {"value": "loading"}}},
        {"id": 2, "result": {"result": {"value": "complete"}}},
        {"id": 3, "result": {"result": {"value": "<html>real</html>"}}},
    ])
    out = asyncio.run(_read_page(_Session(ws, call_timeout=5), wait_s=1.0))
    assert out == "<html>real</html>"
    assert [m["method"] for m in ws.sent] == ["Runtime.evaluate"] * 3


def test_read_page_cdp_error_is_port_error():
    ws = FakeWS([{"id": 1, "error": {"code": -32601, "message": "nope"}}])
    with pytest.raises(PortError):
        asyncio.run(_read_page(_Session(ws, call_timeout=5), wait_s=1.0))


def _run_render_fallback(monkeypatch, tmp_path, desktop):
    async def fake_render(url, **kw):
        return CHALLENGE.decode()

    async def fake_desktop(url, *, port, deadline_s=15.0):
        return await desktop(url, port=port)

    monkeypatch.setattr(pipeline, "render_html", fake_render)
    monkeypatch.setattr(pipeline, "render_html_desktop", fake_desktop)
    url = "https://example.com/page"
    extracted = ExtractRecord(text="short", fields={"text": "short"})
    return asyncio.run(pipeline._render_fallback(url, extracted, 20.0, _Scope()))


class _Scope:
    def register_process(self, pid):
        pass


def test_desktop_lane_recovers_challenge_render(monkeypatch, tmp_path):
    monkeypatch.setenv("CRAWL_DESKTOP_CDP", "9333")

    async def desktop(url, port):
        return REAL.decode()

    out = _run_render_fallback(monkeypatch, tmp_path, desktop)
    assert "The opinion text." in out.text


def test_desktop_lane_failure_keeps_headless_result(monkeypatch, tmp_path):
    monkeypatch.setenv("CRAWL_DESKTOP_CDP", "9333")

    async def desktop(url, port):
        raise PortError("browser went away")

    out = _run_render_fallback(monkeypatch, tmp_path, desktop)
    assert "gokuProps" not in out.text
    assert "desktop_cdp_error" in out.fields


def test_desktop_lane_off_never_calls_it(monkeypatch, tmp_path):
    monkeypatch.delenv("CRAWL_DESKTOP_CDP", raising=False)

    async def desktop(url, port):
        raise AssertionError("must not be called without CRAWL_DESKTOP_CDP")

    _run_render_fallback(monkeypatch, tmp_path, desktop)
