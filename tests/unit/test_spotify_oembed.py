import io
import json
import urllib.request

from crawl.adapters import spotify_oembed

URL = (
    "https://open.spotify.com/track/2vs945wWdRfEgkx31miOr9"
    "?si=Lj1gFrZhQ2SZfoCcdNkb_Q"
)
TRACK = "2vs945wWdRfEgkx31miOr9"


class _Resp(io.BytesIO):
    def __init__(self, payload):
        super().__init__(json.dumps(payload).encode())
        self.status = 200

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_parse_track():
    assert spotify_oembed.parse_track(URL) == (
        TRACK, f"https://open.spotify.com/track/{TRACK}"
    )


def test_fetch_renders_exact_track(monkeypatch):
    seen = {}

    def fake(req, timeout=None):
        seen["url"] = req.full_url
        return _Resp({
            "title": "Elf on the Shelf",
            "iframe_url": f"https://open.spotify.com/embed/track/{TRACK}?utm_source=oembed",
        })

    monkeypatch.setattr(urllib.request, "urlopen", fake)
    out = spotify_oembed.fetch_text(URL, timeout=5)
    assert TRACK in seen["url"]
    assert out and TRACK in out and "Elf on the Shelf" in out
