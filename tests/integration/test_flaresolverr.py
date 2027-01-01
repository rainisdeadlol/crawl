from __future__ import annotations

import asyncio
import json
import urllib.request

import pytest

from crawl.adapters.flaresolverr import FlareSolverrPort, is_challenge
from crawl.ports import PortError

CF_INTERSTITIAL = b"""<!DOCTYPE html><html><head><title>Just a moment...</title>
<script src="/cdn-cgi/challenge-platform/h/b/orchestrate/chl_page/v1"></script>
</head><body><h1>Checking your browser before accessing example.com</h1>
<p id="challenge-error-text">Enable JavaScript and cookies to continue</p>
</body></html>"""

ARTICLE = b"""<!DOCTYPE html><html><head><title>An article</title></head>
<body><h1>The quiet hours of a Monday morning</h1>
<p>A plain article about brewing coffee and reading the news.</p></body></html>"""


class _FakeResponse:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload

    def read(self) -> bytes:
        return self.payload

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *exc: object) -> bool:
        return False


def _ok_payload() -> bytes:
    return json.dumps(
        {
            "status": "ok",
            "solution": {
                "response": "<html><body><h1>Solved</h1></body></html>",
                "status": 200,
                "url": "https://example.com/final",
            },
        }
    ).encode("utf-8")


def test_is_challenge_detects_cloudflare_interstitial() -> None:
    assert is_challenge(CF_INTERSTITIAL) is True


def test_is_challenge_false_for_normal_article() -> None:
    assert is_challenge(ARTICLE) is False


def test_is_challenge_false_for_large_body() -> None:
    # Interstitials are small; a large body is never scanned for markers.
    big = b"just a moment cf-chl " + b"x" * 600_000
    assert is_challenge(big) is False


def test_vendor_block_markers_corroborate() -> None:
    # trawl's vendor catalog: Akamai / Incapsula / DataDome / PerimeterX
    # strings. Two-marker rule holds: one vendor token in prose stays content.
    assert is_challenge(b"<html><body>akam_blocked pardon our interruption</body></html>")
    assert is_challenge(b"<html><body>dd-captcha px-captcha</body></html>")
    assert not is_challenge(b"<html><body>akam_blocked</body></html>")
    assert not is_challenge(
        b"<html><body><p>the form loads /recaptcha/api.js for the contact page"
        b" and the harbor crane lifted a copper kettle onto the manifest.</p></body></html>"
    )


def test_fetch_returns_solved_html(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}

    def fake_urlopen(request: object, timeout: float | None = None) -> _FakeResponse:
        seen["request"] = request
        seen["timeout"] = timeout
        return _FakeResponse(_ok_payload())

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    port = FlareSolverrPort(endpoint="http://127.0.0.1:9999", timeout=5.0)
    record = asyncio.run(port.fetch("https://example.com/page"))

    assert record.status == 200
    assert record.body == b"<html><body><h1>Solved</h1></body></html>"
    assert record.final_url == "https://example.com/final"
    assert record.url == "https://example.com/page"
    assert seen["timeout"] == 5.0

    request = seen["request"]
    assert isinstance(request, urllib.request.Request)
    assert request.full_url == "http://127.0.0.1:9999/v1"
    assert request.get_method() == "POST"
    sent = json.loads(bytes(request.data))
    assert sent == {"cmd": "request.get", "url": "https://example.com/page", "maxTimeout": 5000}


def test_fetch_raises_port_error_when_unreachable(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(request: object, timeout: float | None = None) -> _FakeResponse:
        raise ConnectionRefusedError(111, "Connection refused")

    monkeypatch.setattr(urllib.request, "urlopen", refuse)

    with pytest.raises(PortError):
        asyncio.run(FlareSolverrPort().fetch("https://example.com/page"))


def test_fetch_raises_port_error_on_non_ok_status(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = json.dumps({"status": "error", "message": "challenge not solved"}).encode()
    monkeypatch.setattr(
        urllib.request, "urlopen", lambda request, timeout=None: _FakeResponse(payload)
    )

    with pytest.raises(PortError):
        asyncio.run(FlareSolverrPort().fetch("https://example.com/page"))


def test_fetch_raises_port_error_on_bad_json(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        urllib.request, "urlopen", lambda request, timeout=None: _FakeResponse(b"not json")
    )

    with pytest.raises(PortError):
        asyncio.run(FlareSolverrPort().fetch("https://example.com/page"))


def test_is_challenge_detects_waf_script_wall() -> None:
    body = (
        b'<html><body>var i = 1795431296; '
        b'function triggerInterstitialChallenge() { xhr.open("/_sec/verify"); }'
        b'</body></html>'
    )
    assert is_challenge(body) is True


def test_is_challenge_detects_js_disabled_wall() -> None:
    body = (
        b"<html><body>JavaScript is disabled. "
        b"Enable JavaScript and then reload the page.</body></html>"
    )
    assert is_challenge(body) is True


def test_is_challenge_false_for_article_quoting_one_phrase() -> None:
    body = b"<p>Just a moment, the article then continued normally for a long time.</p>"
    assert is_challenge(body) is False


def test_endpoint_resolution_order(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CRAWL_FLARESOLVERR_URL", raising=False)
    assert FlareSolverrPort().endpoint == "http://127.0.0.1:8191"
    monkeypatch.setenv("CRAWL_FLARESOLVERR_URL", "http://127.0.0.1:9999")
    assert FlareSolverrPort().endpoint == "http://127.0.0.1:9999"
    assert FlareSolverrPort(endpoint="http://explicit:1").endpoint == "http://explicit:1"
