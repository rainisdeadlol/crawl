"""The census and SEC adapters' gates, renderers and guarded fetch paths.

Both are exact-first-party adapters: a strict URL gate, a bounded fetch, a
validated render. These tests pin the pure half (the gate, the renderer, the
accepted check) and the refusal branches with the network stubbed - the same
shape as the other recovery-adapter tests, no live traffic.
"""
from __future__ import annotations

import io
import urllib.error

from crawl.adapters import census_table, edgar


class _FakeResponse(io.BytesIO):
    def __init__(self, data: bytes, status: int = 200, url: str = "") -> None:
        super().__init__(data)
        self.status = status
        self._url = url

    def geturl(self) -> str:
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


# --- census -----------------------------------------------------------------


def test_census_parse_table_gate():
    good = "https://data.census.gov/table?g=010XX00US&tid=ACSDP1Y2022.DP05"
    assert census_table.parse_table(good) == ("010XX00US", "ACSDP1Y2022.DP05")
    assert census_table.parse_table("https://data.census.gov/table?g=bad key&tid=X") is None
    assert census_table.parse_table("https://example.com/table?g=A&tid=B") is None
    assert census_table.parse_table("https://data.census.gov/table") is None


def test_census_render():
    data = {"response": {"data": [["NAME", "Pop"], ["Alabama", 5000], {"note": "x"}]}}
    out = census_table.render(data, "geo1", "T1")
    assert out is not None and "Table ID: T1" in out and "Alabama 5000" in out and "note: x" in out
    assert census_table.render([], "g", "t") is None
    assert census_table.render({"response": {"data": []}}, "g", "t") is None
    assert census_table.render({"response": "nope"}, "g", "t") is None


def test_census_fetch_network_error_and_bad_json(monkeypatch):
    url = "https://data.census.gov/table?g=010XX00US&tid=ACSDP1Y2022.DP05"

    def boom(*_a, **_k):
        raise urllib.error.URLError("down")

    monkeypatch.setattr(urllib.request, "urlopen", boom)
    assert census_table.fetch_text(url) is None
    monkeypatch.setattr(urllib.request, "urlopen", lambda *_a, **_k: _FakeResponse(b"not json"))
    assert census_table.fetch_text(url) is None


# --- SEC edgar --------------------------------------------------------------


def test_edgar_accepted_gate():
    ok = "https://www.sec.gov/Archives/edgar/data/320193/000032019318000145/aapl-20180929.htm"
    assert edgar.accepted(ok) is True
    assert edgar.accepted("https://www.sec.gov/about.htm") is False
    assert edgar.accepted("http://www.sec.gov/Archives/edgar/data/1/2/x.htm") is False
    assert edgar.accepted("https://example.com/Archives/edgar/data/1/2/x.htm") is False


def test_edgar_get_bounds_and_status(monkeypatch):
    url = "https://www.sec.gov/Archives/edgar/data/1/2/x.htm"
    monkeypatch.setattr(
        urllib.request, "urlopen", lambda *_a, **_k: _FakeResponse(b"<html>ok</html>", 200, url)
    )
    raw, status, final = edgar._get(url, 5.0)
    assert raw == b"<html>ok</html>" and status == 200 and final == url


def test_edgar_fetch_network_error(monkeypatch):
    def boom(*_a, **_k):
        raise urllib.error.URLError("down")

    monkeypatch.setattr(urllib.request, "urlopen", boom)
    url = "https://www.sec.gov/Archives/edgar/data/1/2/x.htm"
    assert edgar.fetch(url, timeout=5.0) is None
