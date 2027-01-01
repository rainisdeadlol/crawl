"""OSM map adapter: URL parsing, rendering, and the fetched lookup."""
import json

from crawl.adapters import osm_geo

OSM_JSON = json.dumps([
    {"name": "Tour Eiffel", "display_name": "Tour Eiffel, 5, Avenue Anatole France, Paris",
     "type": "tower", "class": "man_made", "lat": "48.8582599", "lon": "2.2945006"},
]).encode()


class _FakeResponse:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload

    def read(self) -> bytes:
        return self.payload

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_parse_osm_query_and_coordinates():
    assert osm_geo.parse_request(
        "https://www.openstreetmap.org/search?query=eiffel+tower") == "eiffel tower"
    assert osm_geo.parse_request(
        "https://www.openstreetmap.org/#map=17/48.8584/2.2945") == "48.8584,2.2945"


def test_parse_google_maps_reads_name_or_coords_only():
    assert osm_geo.parse_request(
        "https://www.google.com/maps/place/Tour+Eiffel/@48.8584,2.2945,17z/data=!3m1") == "Tour Eiffel"
    assert osm_geo.parse_request(
        "https://www.google.com/maps/@48.8584,2.2945,15z") == "48.8584,2.2945"


def test_non_map_urls_are_none():
    assert osm_geo.parse_request("https://example.com/article") is None
    assert osm_geo.parse_request("https://www.google.com/search?q=eiffel") is None
    assert osm_geo.parse_request("not a url at all") is None


def test_fetch_text_renders_places(monkeypatch):
    seen = {}

    def fake_urlopen(req, timeout=0):
        seen["url"] = req.full_url
        seen["ua"] = req.get_header("User-agent")
        return _FakeResponse(OSM_JSON)

    monkeypatch.setattr(osm_geo.urllib.request, "urlopen", fake_urlopen)
    text = osm_geo.fetch_text("https://www.openstreetmap.org/search?query=eiffel+tower")
    assert "Tour Eiffel" in text
    assert "48.8582599, 2.2945006" in text
    assert "nominatim.openstreetmap.org/search" in seen["url"]
    assert seen["ua"] == osm_geo._UA


def test_fetch_text_coordinates_use_reverse(monkeypatch):
    seen = {}

    def fake_urlopen(req, timeout=0):
        seen["url"] = req.full_url
        return _FakeResponse(OSM_JSON)

    monkeypatch.setattr(osm_geo.urllib.request, "urlopen", fake_urlopen)
    osm_geo.fetch_text("https://www.openstreetmap.org/#map=17/48.8584/2.2945")
    assert "nominatim.openstreetmap.org/reverse" in seen["url"]
    assert "lat=48.8584" in seen["url"]


def test_fetch_text_network_miss_is_none(monkeypatch):
    def boom(req, timeout=0):
        raise OSError("down")

    monkeypatch.setattr(osm_geo.urllib.request, "urlopen", boom)
    assert osm_geo.fetch_text("https://www.openstreetmap.org/search?query=x") is None
    assert osm_geo.fetch_text("https://example.com/") is None
