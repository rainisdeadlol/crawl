"""The plain synchronous urllib GET is owned by crawl._internal.plain_http."""
from __future__ import annotations

import importlib

import pytest

from crawl._internal import plain_http


class _FakeResponse:
    def __init__(self) -> None:
        self.status = 200
        self.read_sizes: list[int] = []

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *exc: object) -> bool:
        return False

    def read(self, n: int = -1) -> bytes:
        self.read_sizes.append(n)
        return b"x" * n


def test_get_sends_headers_and_reads_limit_plus_one(monkeypatch):
    captured: dict[str, object] = {}
    response = _FakeResponse()

    def fake_urlopen(req, timeout=None):
        captured["req"] = req
        captured["timeout"] = timeout
        return response

    monkeypatch.setattr(plain_http.urllib.request, "urlopen", fake_urlopen)

    body, status = plain_http.get(
        "https://example.test/x", 3.5, accept="text/html", user_agent="ua/1", limit=7
    )

    assert captured["req"].headers["Accept"] == "text/html"
    assert captured["req"].headers["User-agent"] == "ua/1"
    assert captured["timeout"] == 3.5
    assert response.read_sizes == [8]
    assert body == b"x" * 8
    assert status == 200


_ROWS = [
    ("crawl.adapters.crossref", "_get", "application/json", "crawl/0.1 (exact Crossref DOI route)", 2_000_000),
    ("crawl.adapters.discourse", "_get", "application/json", "crawl/0.1 (TRACE retrieval research)", 2_000_000),
    ("crawl.adapters.enhancedvoting", "_get", "application/json", "crawl/0.1 (public election API)", 2_000_000),
    ("crawl.adapters.first_party_json", "_get", "application/json", "crawl/0.1 (exact first-party route)", 2_000_000),
    ("crawl.adapters.first_party_json", "_get_html", "text/html", "crawl/0.1 (exact first-party route)", 2_000_000),
    ("crawl.adapters.first_party_json", "_get_bytes", "*/*", "crawl/0.1 (exact first-party route)", 2_000_000),
    ("crawl.adapters.hackernews", "_get", "application/json", "crawl/0.1 (TRACE retrieval research)", 200_000),
    ("crawl.adapters.justice", "_get", "application/json", "crawl/0.1", 512_000),
    ("crawl.adapters.kxan_wp", "_get", "application/json", "crawl/0.1 (exact KXAN route)", 2_000_000),
    ("crawl.adapters.news_rss", "_get", "application/rss+xml, application/xml", "crawl/0.1", 512_000),
    ("crawl.adapters.optica_crossref", "_get", "application/json", "crawl/0.1 (exact Optica route)", 2_000_000),
    ("crawl.adapters.stackoverflow", "_get", "application/json", "crawl/0.1", 512_000),
]


@pytest.mark.parametrize("module_path,attr,accept,user_agent,limit", _ROWS)
def test_every_wrapper_delegates_with_its_constants(
    monkeypatch, module_path, attr, accept, user_agent, limit
):
    module = importlib.import_module(module_path)
    captured: dict[str, object] = {}

    def recorder(url, timeout, *, accept, user_agent, limit):
        captured.update(url=url, timeout=timeout, accept=accept, user_agent=user_agent, limit=limit)
        return b"", 200

    monkeypatch.setattr(plain_http, "get", recorder)

    body, status = getattr(module, attr)("https://example.test/x", 4.0)
    assert body == b"" and status == 200
    assert captured == {
        "url": "https://example.test/x",
        "timeout": 4.0,
        "accept": accept,
        "user_agent": user_agent,
        "limit": limit,
    }

    if attr == "_get_bytes":
        getattr(module, attr)("https://example.test/x", 4.0, limit=123)
        assert captured["limit"] == 123
