import io
import json
import urllib.request

from crawl.adapters import youtube_oembed

URL = "https://youtube.com/watch?v=SvJu8IZKshs?is=0-rxs5KbE9GdAmGd"
VIDEO = "SvJu8IZKshs"


class _Resp(io.BytesIO):
    def __init__(self, payload):
        super().__init__(json.dumps(payload).encode())
        self.status = 200

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_parse_malformed_query():
    assert youtube_oembed.parse_video(URL) == (
        VIDEO, f"https://www.youtube.com/watch?v={VIDEO}"
    )


def test_fetch_renders_exact_video(monkeypatch):
    seen = {}

    def fake(req, timeout=None):
        seen["url"] = req.full_url
        return _Resp({
            "title": "Episode 82: Producing Music with Tommee Profitt",
            "author_name": "Full Circle Music",
            "thumbnail_url": f"https://i.ytimg.com/vi/{VIDEO}/hqdefault.jpg",
        })

    monkeypatch.setattr(urllib.request, "urlopen", fake)
    out = youtube_oembed.fetch_text(URL, timeout=5)
    assert VIDEO in seen["url"]
    assert out and VIDEO in out and "Full Circle Music" in out
