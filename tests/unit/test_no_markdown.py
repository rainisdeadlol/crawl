"""CRAWL_NO_MARKDOWN: empty markdown, identical text, second pass skipped."""

from crawl.adapters.extract import _extraction_html, _trafilatura_surface  # noqa: E402

_PAGE = (
    "<html><head><title>Doc</title></head><body>"
    "<h1>Heading</h1>"
    "<p>Enough prose for the extractor to accept this page as usable "
    "content, with a <a href='https://example.com/docs'>link</a> and "
    "some trailing words to clear the text floor.</p>"
    "</body></html>"
)


def test_no_markdown_keeps_text_and_empties_markdown(monkeypatch):
    html = _extraction_html(_PAGE)
    with_md = _trafilatura_surface(html)
    monkeypatch.setenv("CRAWL_NO_MARKDOWN", "1")
    no_md = _trafilatura_surface(html)
    monkeypatch.delenv("CRAWL_NO_MARKDOWN")
    assert no_md.text == with_md.text
    assert no_md.markdown == ""
    assert with_md.markdown != ""
