"""O11: the catalog lane swap must not re-encode + re-decode its own output.

_strip_catalog_boilerplate returns a str; the second extraction used to
encode it to bytes just so _extract_once_context could decode it back.
The override keeps the str (a utf-8 roundtrip is exact, so bytes are
preserved by construction) and skips both string copies.
"""
from __future__ import annotations

from crawl.adapters.extract import TrafilaturaExtractPort

_SWAP_PAGE = (
    "<html><head><title>C</title></head><body>"
    "<nav>" + "".join(f'<a href="/c/{i}">cat {i}</a>' for i in range(30)) + "</nav>"
    + "".join(
        f'<li class="p"><a href="/p/s{i}">product {i}</a><span>${i}.99</span></li>'
        for i in range(6)
    )
    + "<p>short body text</p>"
    "</body></html>"
)


def test_extract_once_context_accepts_decoded_html_override():
    port = TrafilaturaExtractPort()
    record, _doc, _chrome = port._extract_once_context(
        b"", "https://example.test/x",
        html_override="<html><body><p>override body text wins over empty bytes</p>"
                      "</body></html>",
    )
    assert record.text and "override body text" in record.text


def test_catalog_lane_swap_reuses_the_decoded_str():
    calls: list[tuple] = []

    class Spy(TrafilaturaExtractPort):
        def _extract_once_context(self, body, url, **kwargs):
            calls.append((body, kwargs))
            return super()._extract_once_context(body, url, **kwargs)

    port = Spy()
    record, _doc, _chrome = port._extract_once_context(
        _SWAP_PAGE.encode(), "https://example.test/c/shoes", need_chrome=True
    )
    base_calls = len(calls)
    assert base_calls >= 1
    swapped = port._catalog_lane_swap(_SWAP_PAGE, record, "https://example.test/c/shoes")
    assert swapped is not None
    # the swap ran a second extraction; its body arg must be the override
    # str (no re-encoded bytes) when one was needed
    second = calls[base_calls] if len(calls) > base_calls else None
    assert second is not None, "swap did not run a second extraction"
    body, kwargs = second
    assert isinstance(kwargs.get("html_override"), str)
    assert body == b""
