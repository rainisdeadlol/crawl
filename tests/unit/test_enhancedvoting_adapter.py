import io
import json
import urllib.request

from crawl.adapters import enhancedvoting

URL = (
    "https://app.enhancedvoting.com/results/public/ulster-county-ny/"
    "elections/GE2026_20261019155937"
)
API = (
    "https://app.enhancedvoting.com/results/public/api/elections/"
    "ulster-county-ny/GE2026_20261019155937"
)


class _Response(io.BytesIO):
    def __init__(self, payload):
        super().__init__(json.dumps(payload).encode())
        self.status = 200

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_parse_exact_election_url():
    assert enhancedvoting.parse_election(URL) == (
        "ulster-county-ny", "GE2026_20261019155937"
    )
    assert enhancedvoting.parse_election("https://app.enhancedvoting.com/results/public/") is None


def test_fetch_renders_exact_public_election(monkeypatch):
    seen = {}

    def fake(req, timeout=None):
        seen["url"] = req.full_url
        return _Response({
            "name": "2026 General Election",
            "electionDate": "2026-11-03",
            "isProduction": True,
            "totalBallotsCast": 0,
        })

    monkeypatch.setattr(urllib.request, "urlopen", fake)
    out = enhancedvoting.fetch_text(URL, timeout=5)
    assert seen["url"] == API
    assert "2026 General Election" in out
    assert "GE2026_20261019155937" in out
