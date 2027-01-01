"""The thin swap must not replace a primary that already carries the prose.

Copyright 2026 Example Signals, Inc.
"""
from __future__ import annotations

from crawl.adapters import extract as extract_adapter

# Large enough that the primary is under 2% of the raw body, small enough to
# stay under the mega-DOM bound, so the swap condition itself holds.
_CSS = "/* " + "body{color:#333;}" * 900 + " */"
_ITEMS = "".join(
    f"<li><a href='/section/{i}'>Section {i} navigation label</a></li>"
    for i in range(80)
)
PROSE_PAGE = (
    "<html><head><title>Install Guide</title><style>"
    + _CSS
    + "</style></head><body><aside><ul>"
    + _ITEMS
    + "</ul></aside><main><h1>Install Guide</h1><p>"
    "Run the installer then restart the service to apply the configuration."
    "</p></main></body></html>"
)


def test_thin_swap_keeps_a_prose_covering_primary() -> None:
    record = extract_adapter.TrafilaturaExtractPort().extract(
        PROSE_PAGE.encode(), "https://docs.test/install"
    )
    assert "Run the installer" in record.text
    assert "Section 17" not in record.text, (
        "the lxml floor must not replace prose trafilatura already carried"
    )
    assert len(record.text) < 1024


def test_thin_swap_skips_on_coverage_at_the_recovery_floor() -> None:
    from crawl._internal.structured_blocks import prose_coverage

    raw = extract_adapter._decode(PROSE_PAGE.encode())
    stripped = extract_adapter._strip_noise(raw)
    document = extract_adapter._parse(stripped)
    assert document is not None
    primary = extract_adapter._trafilatura_surface(stripped)
    fallback = extract_adapter._lxml_surface(stripped, raw, "body")
    assert len(fallback.text) > len(primary.text)
    assert prose_coverage(document, primary.text) >= 0.5

    kept = extract_adapter._recover_thin(primary, fallback, raw, document)
    assert kept.text == primary.text


def test_thin_swap_still_recovers_a_covering_less_primary() -> None:
    from crawl.schema import ExtractRecord

    kept = extract_adapter._recover_thin(
        ExtractRecord(text="short"),
        ExtractRecord(text="floor " * 3000),
        "x" * 6000,
    )
    assert kept.text == "floor " * 3000
