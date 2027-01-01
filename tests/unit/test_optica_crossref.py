import io
import json
import urllib.parse
import urllib.request

from crawl.adapters import optica_crossref

URL = "https://opg.optica.org/abstract.cfm?URI=oe-34-23-44025"


class _Response(io.BytesIO):
    def __init__(self, payload):
        super().__init__(json.dumps(payload).encode())
        self.status = 200

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_parse_uri():
    assert optica_crossref.parse_uri(URL) == "oe-34-23-44025"
    assert optica_crossref.parse_uri("https://opg.optica.org/other") is None


def test_fetch_requires_exact_resource_and_issue(monkeypatch):
    seen = {}
    wrong = {
        "DOI": "10.1/wrong",
        "title": ["Wrong article"],
        "resource": {"primary": {"URL": "https://elsewhere.test/x"}},
    }
    right = {
        "DOI": "10.1364/oe.612461",
        "title": ["Damage-growth performance in dielectric mirrors"],
        "volume": "34",
        "issue": "23",
        "page": "44025",
        "resource": {"primary": {"URL": URL}},
        "author": [{"name": "A. Researcher"}],
        "abstract": "The paper measures damage growth in multilayer mirrors.",
        "container-title": ["Optics Express"],
    }

    def fake(req, timeout=None):
        seen["url"] = req.full_url
        return _Response({"message": {"items": [wrong, right]}})

    monkeypatch.setattr(urllib.request, "urlopen", fake)
    out = optica_crossref.fetch_text(URL, timeout=5)
    assert "10.1364/oe.612461" in out
    assert "Damage-growth" in out
    assert "wrong" not in seen["url"]
