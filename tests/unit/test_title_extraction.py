"""H1 preference for page titles (stolen from miaozx/webparser 77ff47b)."""

from lxml import html as lxml_html

from crawl.adapters.extract import _source_h1, _trafilatura_surface


def _page(title: str, h1: str) -> str:
    return (
        f"<html><head><title>{title}</title></head><body><article>"
        f"<h1>{h1}</h1>"
        + "<p>" + ("A sentence with enough words to extract as main content. " * 60) + "</p>"
        + "</article></body></html>"
    )


def test_h1_preferred_when_contained_in_title():
    assert _trafilatura_surface(_page("My Article | Example", "My Article")).title == "My Article"


def test_h1_ignored_when_short():
    assert _trafilatura_surface(_page("My Article | Example", "Home")).title == "My Article | Example"


def test_h1_ignored_when_short_relative_to_title():
    assert _trafilatura_surface(_page("Golden Report Three", "Report")).title == "Golden Report Three"


def test_h1_ignored_when_not_contained():
    result = _trafilatura_surface(_page("My Article | Example", "Different Headline"))
    assert result.title == "My Article | Example"


def test_source_h1_handles_none_and_no_heading():
    assert _source_h1(None) == ""
    assert _source_h1(lxml_html.fromstring("<html><body><p>no heading</p></body></html>")) == ""
