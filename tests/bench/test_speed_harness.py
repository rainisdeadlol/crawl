"""The harness fixtures must exercise the two paths they claim to."""
from bench.speed import SHELL_PAGE, STATIC_PAGE
from crawl.adapters.extract import TrafilaturaExtractPort
from crawl.pipeline import _looks_like_js_shell


def test_static_page_does_not_trip_the_render_predicate():
    text = TrafilaturaExtractPort().extract(STATIC_PAGE, "http://x.test/").text
    # Long text means the short-text render branch cannot fire.
    assert len(text.strip()) >= 800
    assert not _looks_like_js_shell(STATIC_PAGE, text)


def test_shell_page_trips_the_render_predicate():
    assert _looks_like_js_shell(SHELL_PAGE, "")
