import io
import json
import urllib.request

from crawl.adapters import kgl_abstract

URL = (
    "https://radiation-research.kglmeridian.com/view/journals/rare/aop/"
    "article-10.1667-RADE-25-00238.1/article-10.1667-RADE-25-00238.1.xml"
)
DOI = "10.1667/RADE-25-00238.1"


class _Resp(io.BytesIO):
    def __init__(self, payload):
        super().__init__(json.dumps(payload).encode())
        self.status = 200

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_parse_exact_doi():
    assert kgl_abstract.parse_doi(URL) == DOI
    assert kgl_abstract.parse_doi(URL + "?x=1") is None


def test_fetch_renders_exact_crossref_abstract(monkeypatch):
    seen = {}

    def fake(req, timeout=None):
        seen["url"] = req.full_url
        return _Resp({"message": {
            "DOI": DOI,
            "title": ["Impact of Dose, Time, and Gaps on FLASH Effect"],
            "author": [{"name": "A. Researcher"}],
            "abstract": "Preclinical FLASH animal studies have employed large single doses. " * 12,
            "container-title": ["Radiation Research"],
        }})

    monkeypatch.setattr(urllib.request, "urlopen", fake)
    out = kgl_abstract.fetch_text(URL, timeout=5)
    assert DOI.lower() in seen["url"].lower()
    assert out and DOI in out and "FLASH" in out
