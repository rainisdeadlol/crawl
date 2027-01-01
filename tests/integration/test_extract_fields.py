from crawl.adapters.extract import TrafilaturaExtractPort
from crawl.ports import ExtractRecord

ARTICLE = """<html><head>
<title>Fixture Title</title>
<meta name="author" content="Ada Lovelace">
<meta name="description" content="A fixture page.">
</head><body>
<article><h1>Fixture Heading</h1>
<p>Paragraph number 0 with enough words to look like real article body text about crawling and extraction quality.</p>
<p>Paragraph number 1 with enough words to look like real article body text about crawling and extraction quality.</p>
<p>Paragraph number 2 with enough words to look like real article body text about crawling and extraction quality.</p>
<p>Paragraph number 3 with enough words to look like real article body text about crawling and extraction quality.</p>
<p>Paragraph number 4 with enough words to look like real article body text about crawling and extraction quality.</p>
<p>Paragraph number 5 with enough words to look like real article body text about crawling and extraction quality.</p>
<table><tr><th>Name</th><th>Count</th></tr><tr><td>alpha</td><td>3</td></tr><tr><td>beta</td><td>7</td></tr></table>
<p>Closing paragraph with a <a href="https://example.com/docs">link</a>.</p>
</article></body></html>"""

PORT = TrafilaturaExtractPort()
URL = "https://example.test/article"


def test_extract_port_fields():
    record = PORT.extract(ARTICLE.encode(), URL)
    assert isinstance(record, ExtractRecord)
    assert record.title == "Fixture Title"
    assert "Paragraph number 0" in record.text
    assert record.fields["author"] == "Ada Lovelace"
    assert record.fields["excerpt"] == "A fixture page."


def test_extract_markdown_has_heading_link_table():
    record = PORT.extract(ARTICLE.encode(), URL)
    assert record.markdown.lstrip().startswith("# ")
    assert "[link](https://example.com/docs)" in record.markdown
    assert "| Name | Count |" in record.markdown


def test_extract_tables_rows():
    record = PORT.extract(ARTICLE.encode(), URL)
    assert record.tables == [
        {"rows": [["Name", "Count"], ["alpha", "3"], ["beta", "7"]]}
    ]


def test_extract_lxml_fallback_when_trafilatura_fails(monkeypatch):
    import trafilatura

    def boom(*args, **kwargs):
        raise RuntimeError("trafilatura unavailable")

    monkeypatch.setattr(trafilatura, "extract", boom)
    record = PORT.extract(ARTICLE.encode(), URL)
    assert record.title == "Fixture Title"
    assert "Paragraph number 0" in record.text
    assert record.markdown
    assert record.tables[0]["rows"][0] == ["Name", "Count"]


def test_extract_thin_page_not_empty_record():
    body = b"<html><head><title>Head Only Title</title></head><body></body></html>"
    record = PORT.extract(body, "https://example.test/thin")
    assert record.title == "Head Only Title"
    assert record.text == "Head Only Title"
    assert record.markdown
