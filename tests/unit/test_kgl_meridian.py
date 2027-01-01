from crawl.adapters import kgl_meridian as kgl

URL = (
    "https://asrjournals-asrh.kglmeridian.com/view/journals/asrh/2/1/"
    "article-p39.xml"
)
URI = "/journals/asrh/2/1/article-p39.xml"


class _Resp:
    def __init__(self, body=b""):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, n=-1):
        return self.body


class _Opener:
    def __init__(self):
        self.calls = []

    def open(self, req, timeout=None):
        self.calls.append(req.full_url)
        if req.full_url.endswith("/view" + URI):
            return _Resp(b"<html>shell</html>")
        assert req.get_header("X-pf-content-uri") == URI
        return _Resp(
            f"<article><uri>{URI}</uri><body>Article text.</body></article>".encode()
        )


def test_parse_exact_article():
    assert kgl.parse_article(URL) == (
        "asrh", URI, "https://asrjournals-asrh.kglmeridian.com"
    )
    assert kgl.parse_article(URL + "?x=1") is None


def test_fetch_requires_shell_cookies_and_exact_uri(monkeypatch):
    opener = _Opener()
    monkeypatch.setattr(kgl.urllib.request, "build_opener", lambda handler: opener)
    out = kgl.fetch_text(URL, timeout=5)
    assert out and URI in out and "Article text" in out
    assert len(opener.calls) == 2


def test_fetch_rejects_body_without_exact_uri(monkeypatch):
    class Wrong(_Opener):
        def open(self, req, timeout=None):
            if req.full_url.endswith("/view" + URI):
                return _Resp(b"<html>shell</html>")
            return _Resp(b"<article><uri>/other.xml</uri></article>")

    monkeypatch.setattr(kgl.urllib.request, "build_opener", lambda handler: Wrong())
    assert kgl.fetch_text(URL, timeout=5) is None
