import base64
import json

import pytest

from crawl._internal import datamine

PROSE = "A readable prose string with enough real words"


def _json_block(payload: str) -> str:
    return f'<script type="application/json">{payload}</script>'


def test_next_data_json():
    html = (
        '<script id="__NEXT_DATA__" type="application/json">'
        '{"props":{"pageProps":{"title":"A readable title here",'
        '"body":"Some long prose body that has enough words to pass the filter."}}}</script>'
    )
    out = datamine.extract_route_data(html)
    assert any("readable title" in s for s in out)


def test_next_flight_plain_prose():
    html = '<script>self.__next_f.push([1,"Some long prose text that is plain content here"])</script>'
    out = datamine.extract_route_data(html)
    assert any("plain content" in s for s in out)


def test_window_state():
    html = (
        '<script>window.__INITIAL_STATE__={"article":{"text":'
        '"A long enough prose sentence with several real words."}}</script>'
    )
    out = datamine.extract_route_data(html)
    assert any("prose sentence" in s for s in out)


def test_json_script_block():
    out = datamine.extract_route_data(_json_block('{"content":"A long enough prose sentence with several real words."}'))
    assert any("prose sentence" in s for s in out)


def test_code_noise_rejected():
    out = datamine.extract_route_data(_json_block('{"code":"function foo(){ return window.document; }"}'))
    assert out == []


def test_empty_html():
    assert datamine.extract_route_data("") == []


def test_sourcemap_urls_line_and_block():
    text = "//# sourceMappingURL=app.js.map\n/*# sourceMappingURL=other.js.map */"
    urls = datamine.sourcemap_urls(text, "https://x.test/static/")
    assert "https://x.test/static/app.js.map" in urls
    assert "https://x.test/static/other.js.map" in urls


def test_parse_source_map_sources_content():
    smap = json.dumps({"sourcesContent": [
        f"const msg = '{PROSE}';", "<p>Some text node prose here</p>"]})
    out = datamine.parse_source_map(smap)
    assert any("readable prose string" in s for s in out)


def test_parse_source_map_no_content():
    assert datamine.parse_source_map('{"sources":["a.js"]}') == []
    assert datamine.parse_source_map("not json") == []


def test_mine_source_maps_data_uri():
    smap = json.dumps({"sourcesContent": [f"const s = '{PROSE}';"]})
    b64 = base64.b64encode(smap.encode()).decode()
    html = f"//# sourceMappingURL=data:application/json;base64,{b64}"
    out = datamine.mine_source_maps(html)
    assert any("readable prose string" in s for s in out)


def test_mine_source_maps_injectable_fetch():
    smap = json.dumps({"sourcesContent": [f"const s = '{PROSE}';"]})
    html = "//# sourceMappingURL=https://x.test/app.js.map"
    out = datamine.mine_source_maps(html, fetch=lambda url: smap)
    assert any("readable prose string" in s for s in out)


def test_mine_source_maps_bad_map_skipped():
    html = "//# sourceMappingURL=https://x.test/app.js.map"

    def boom(url):
        raise OSError("404")

    assert datamine.mine_source_maps(html, fetch=boom) == []


# --- coverage of the remaining branches / error paths ---

def test_flight_push_skips_whitespace():
    html = '<script>self.__next_f.push(   [1,"A long enough prose sentence with real words."])</script>'
    assert datamine.extract_route_data(html)


def test_astro_island_props_and_bad_json():
    good = (
        "<astro-island props='{&quot;content&quot;:&quot;A long enough prose "
        "sentence with several real words.&quot;}'></astro-island>"
    )
    assert any("prose sentence" in s for s in datamine.extract_route_data(good))
    bad = "<astro-island props='{not json}'></astro-island>"
    assert datamine.extract_route_data(bad) == []


def test_sources_content_skips_non_strings():
    smap = json.dumps({"sourcesContent": [123, f"const s = '{PROSE}';"]})
    assert any("readable prose string" in s for s in datamine.parse_source_map(smap))


def test_parse_source_map_stops_at_cap():
    n = datamine._MAX_STRINGS + 10
    many = [f"const s{i} = 'unique prose number {i} with several words';" for i in range(n)]
    assert len(datamine.parse_source_map(json.dumps({"sourcesContent": many}))) == datamine._MAX_STRINGS


def test_mine_source_maps_stops_at_cap():
    n = datamine._MAX_STRINGS + 10
    map_text = json.dumps({"sourcesContent": [
        f"const s{i} = 'unique prose number {i} with several words';" for i in range(n)]})
    text = "//# sourceMappingURL=https://x.test/app.js.map"
    out = datamine.mine_source_maps(text, fetch=lambda _url: map_text)
    assert len(out) == datamine._MAX_STRINGS



def test_flight_json_object_and_list():
    kept = []
    datamine._flight('7:{"content":"A long enough prose sentence with several real words."}', kept.append)
    assert kept
    kept = []
    datamine._flight('7:["A long enough prose sentence with several real words."]', kept.append)
    assert kept


def test_walk_depth_cap_and_list():
    kept = []
    datamine._walk(["A long enough prose sentence with several real words.", 3, None], kept.append)
    assert kept
    datamine._walk("deeply nested", kept.append, depth=21)
    assert len(kept) == 1


def test_raw_json_invalid_returns_none():
    assert datamine._raw_json("not json", 0) is None


def test_prose_filters():
    assert datamine._prose("function(x) here are enough real words to pass") is None  # noise
    assert datamine._prose("这是一个足够长的中文句子用于测试文本提取逻辑") is not None  # CJK
    assert datamine._prose("áéíóúàèìòùâêîôûãõñçßøæ") is not None  # non-ascii
    assert datamine._prose("abcdefghijklmnopqrstuvwxyz") is None  # no whitespace


def test_read_url_rejects_non_http_scheme():
    with pytest.raises(ValueError):
        datamine._read_url("file:///etc/passwd", lambda _url: "")


def test_decode_data_uri_forms():
    with pytest.raises(ValueError):
        datamine._decode_data_uri("data:text/plain")
    assert datamine._decode_data_uri("data:text/plain,hello%20world") == "hello world"


def test_default_fetch_uses_urlopen(monkeypatch):
    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def read(self):
            return b"fetched map body"

    monkeypatch.setattr(datamine.urllib.request, "urlopen", lambda _req, timeout=None: _Resp())
    assert datamine._default_fetch("https://x.test/map") == "fetched map body"


def test_route_data_keeps_prose_before_scalars_from_one_walk():
    html = (
        '<html><body><script type="application/json">'
        '{"b": "Alpha Beta", "a": "The quick brown fox jumps"}'
        "</script></body></html>"
    )
    # Prose strings are collected in the first pass and name-bearing
    # scalars in the second; a scalar appearing earlier in the payload
    # must not reorder ahead of the prose.
    assert datamine.extract_route_data(html) == [
        "The quick brown fox jumps",
        "Alpha Beta",
    ]
