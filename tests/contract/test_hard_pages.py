import pytest

from crawl.adapters.extract import TrafilaturaExtractPort

GOLDEN_HARD_PAGES = {
    "broken-markup": b"<<<div\n",
    "empty": b"",
    "spa-route-data": (
        b"<!doctype html><html><body><script>"
        b"window.__ROUTER_DATA__ = JSON.stringify({"
        b"data:[{id:1,title:'Route Page',body:'<p>Hello from the route.</p>'}]});"
        b"</script></body></html>"
    ),
    "thin-trafilatura": b"<html><body>" + b"<p>x</p>" * 1200 + b"</body></html>",
    "no-title": b"<html><body><p>No title here.</p></body></html>",
    "only-nav": (
        b"<html><body><nav><ul><li><a href='/a'>Home</a></li>"
        b"<li><a href='/b'>About</a></li></ul></nav><main><p>Main content.</p></main></body></html>"
    ),
}


@pytest.mark.parametrize("name,html", sorted(GOLDEN_HARD_PAGES.items()))
def test_extract_hard_pages_do_not_raise(name, html):
    record = TrafilaturaExtractPort().extract(html, "http://example.test/" + name)
    assert isinstance(record.text, str)
    assert isinstance(record.markdown, str)


def test_extract_thin_swaps_to_lxml_floor():
    port = TrafilaturaExtractPort()
    html = GOLDEN_HARD_PAGES["thin-trafilatura"]
    record = port.extract(html, "http://example.test/thin")
    # 1200 short paragraphs: trafilatura is under 2% of the body and lxml must
    # carry the copy.

    assert len(record.text) > 0.2 * len(html)
    assert record.text.count("x") > 100


def test_extract_route_data_mines_short_text():
    port = TrafilaturaExtractPort()
    record = port.extract(
        GOLDEN_HARD_PAGES["spa-route-data"], "http://example.test/spa"
    )
    assert "Route Page" in record.text


def test_extract_no_title_or_nav_still_returns_record():
    port = TrafilaturaExtractPort()
    for name in ("no-title", "only-nav"):
        record = port.extract(GOLDEN_HARD_PAGES[name], "http://example.test/" + name)
        assert isinstance(record.text, str)
