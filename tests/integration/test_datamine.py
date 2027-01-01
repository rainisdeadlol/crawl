from crawl.adapters.extract import TrafilaturaExtractPort

NEXT_SHELL = b"""<html><head><title></title></head><body><div id="__next"></div>
<script id="__NEXT_DATA__" type="application/json">{"props":{"pageProps":{"article":
{"title":"Building a universal crawler","body":"This article explains how modern crawlers
turn client-side state into readable text without waiting for a browser. The key insight
is that Next.js ships its full page state in this very script tag."}}}}</script>
</body></html>"""


def test_spa_route_data_recovered_without_browser():
    rec = TrafilaturaExtractPort().extract(NEXT_SHELL, "https://example.test/post")
    assert "universal crawler" in rec.text
    assert "client-side state" in rec.text


def test_long_static_page_is_not_datamined():
    # The body carries a route-data payload a data-page gate would mine: the
    # long-prose guard must keep it out of the output.
    body = (
        b"<html><head><title>T</title><script>window.__ROUTE__ = "
        b'{"marker": "client-side state"}</script></head><body><p>'
        + b"A normal article paragraph with enough real words. " * 12
        + b"</p></body></html>"
    )
    rec = TrafilaturaExtractPort().extract(body, "https://example.test/a")
    assert "normal article paragraph" in rec.text
    assert "client-side state" not in rec.text
