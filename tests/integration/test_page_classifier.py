"""Page classifier wiring on the public crawl path: JSON, image and fields."""
from __future__ import annotations

import asyncio
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pymupdf
import pytest

from crawl import pipeline
from crawl._internal import classifier
from crawl.api import crawl as api_crawl
from crawl.schema import CrawlRequest, ExtractRecord


@pytest.fixture
def body_server():
    routes: dict[str, tuple[bytes, str]] = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            item = routes.get(self.path)
            if item is None:
                self.send_response(404)
                self.end_headers()
                return
            body, content_type = item
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    yield routes, base
    server.shutdown()
    server.server_close()


def _crawl(url: str, request_id: str):
    request = CrawlRequest(
        schema_version=1,
        url=url,
        request_id=request_id,
        cache_mode="bypass",
        allow_local_fixture=True,
    )
    return asyncio.run(api_crawl(request))


def test_json_url_keeps_payload_and_skips_browser(body_server, monkeypatch):
    routes, base = body_server
    payload = (
        b'{"value":"<script>not a page</script>",'
        b'"note":"keep this json text intact"}'
    )
    routes["/data.json"] = (payload, "application/json")

    render_calls = []

    def fake_render(url, **kwargs):
        render_calls.append(url)
        return "<html><body>rendered junk</body></html>"

    monkeypatch.setattr(pipeline, "render_html", fake_render)
    result = _crawl(f"{base}/data.json", "json-route")

    assert render_calls == [], "structured JSON must not launch a browser render"
    assert result.status == "ok"
    assert "keep this json text intact" in result.fields["text"]
    assert result.fields["page_type"] == "structured"
    assert result.fields["js_required"] is False
    assert result.fields["anti_bot_risk"] is False


def test_image_url_routes_to_pdf_image_extractor(body_server, monkeypatch):
    routes, base = body_server
    source = pymupdf.open()
    page = source.new_page()
    page.insert_text((72, 72), "image route fixture")
    routes["/photo.png"] = (page.get_pixmap().tobytes("png"), "image/png")
    source.close()

    pdf_calls = []

    def fake_pdf_extract(self, body, url):
        pdf_calls.append((type(self).__name__, url))
        return ExtractRecord(text="image route fixture")

    monkeypatch.setattr(pipeline.PdfExtractor, "extract", fake_pdf_extract)
    result = _crawl(f"{base}/photo.png", "image-route")

    assert pdf_calls, "image URL must reach the PDF/image extractor"
    assert result.status == "ok"
    assert result.fields["text"] == "image route fixture"
    assert result.fields["page_type"] == "image"


@pytest.mark.parametrize(
    ("url", "page_type", "js_required", "anti_bot"),
    [
        ("https://github.com/org/repo", "github", True, False),
        ("https://github.com/raw/file.md", "github", False, False),
        ("https://www.reddit.com/r/python", "forum", True, True),
        ("https://youtu.be/abc", "youtube", True, False),
        ("https://www.google.com/maps/search/cafes", "maps", True, True),
        ("https://agency.gov/page", "documentation", False, False),
        ("https://en.wikipedia.org/wiki/Python", "article", False, False),
        ("https://example.com/pricing", "pricing", True, True),
        ("https://pokeapi.co/api/v2/pokemon", "structured", False, False),
        ("https://example.com/docs/guide", "documentation", False, False),
        ("https://example.com/blog/post", "article", False, False),
        ("https://example.com/product/item", "ecommerce", True, False),
        ("https://example.com/report.pdf", "pdf", False, False),
        ("https://example.com/results", "search", False, False),
        ("https://example.com/report.docx", "document", False, False),
        ("https://example.com/data.xml", "structured", False, False),
        ("https://httpbin.org/json", "structured", False, False),
        ("https://example.com/page", "static", False, False),
        ("https://example.com/photo.JPG", "image", False, False),
    ],
)
def test_classify_rule_table(url, page_type, js_required, anti_bot):
    result = classifier.classify(url)
    assert result["page_type"] == page_type
    assert result["js_required"] is js_required
    assert result["anti_bot_risk"] is anti_bot


def test_recommend_first_covers_binary_and_dynamic_lanes():
    assert classifier.recommend_first("pdf", False, False) == [
        "pdfplumber",
        "pdftotext",
        "pdfminer",
    ]
    assert classifier.recommend_first("youtube", True, False) == ["youtube_transcript"]
    assert classifier.recommend_first("github", True, False) == [
        "trafilatura",
        "httpx",
        "firecrawl_scrape",
    ]
    assert classifier.recommend_first("pricing", True, True)[0] == "firecrawl_scrape"
    assert classifier.recommend_first("static", False, False)[0] == "trafilatura"
    assert classifier.recommend_first("image", False, False) == ["tesseract_ocr"]
