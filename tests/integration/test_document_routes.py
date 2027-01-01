"""Document dispatch on the public crawl path: DOCX, then junk-prefixed PDF."""

from __future__ import annotations

import asyncio
import io
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from xml.sax.saxutils import escape

import pymupdf
import pytest

from crawl import crawl, pipeline
from crawl.schema import CrawlRequest

_MAX_BODY = 5 * 1024 * 1024


def _pdf_bytes() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Hello PDF fixture")
    return doc.tobytes()


def _docx_bytes(paragraphs: list[str]) -> bytes:
    xml_body = "".join(
        f'<w:p><w:r><w:t xml:space="preserve">{escape(p)}</w:t></w:r></w:p>'
        for p in paragraphs
    )
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/'
        'wordprocessingml/2006/main">'
        f"<w:body>{xml_body}</w:body></w:document>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as package:
        package.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/'
            'content-types">'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/word/document.xml" ContentType="application/'
            'vnd.openxmlformats-officedocument.wordprocessingml.document.'
            'main+xml"/></Types>',
        )
        package.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/'
            '2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/'
            'officeDocument/2006/relationships/officeDocument" '
            'Target="word/document.xml"/></Relationships>',
        )
        package.writestr("word/document.xml", document)
    return buffer.getvalue()


@pytest.fixture
def body_server():
    """Loopback HTTP server serving the byte bodies tests register by path."""
    routes: dict[str, bytes] = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = routes.get(self.path)
            if body is None:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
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


def _crawl(url: str, request_id: str, **kwargs):
    """Public entry point: no injected ports, real fetch and dispatch."""
    request = CrawlRequest(
        schema_version=1,
        url=url,
        request_id=request_id,
        cache_mode="bypass",
        allow_local_fixture=True,
        **kwargs,
    )
    return asyncio.run(crawl(request))


def test_docx_served_over_http_extracts_text(body_server):
    routes, base = body_server
    routes["/doc.docx"] = _docx_bytes(["Hello from the docx fixture", "Second paragraph"])
    result = _crawl(f"{base}/doc.docx", "docx-route")
    assert result.status == "ok"
    assert "Hello from the docx fixture" in result.fields["text"]


def test_docx_body_over_5mb_is_rejected(body_server):
    routes, base = body_server
    routes["/big.docx"] = b"PK\x03\x04" + b"x" * _MAX_BODY
    result = _crawl(f"{base}/big.docx", "docx-big")
    assert result.status == "error"
    assert "limit" in result.errors[0]


def test_docx_paragraphs_capped_at_200(body_server):
    routes, base = body_server
    routes["/long.docx"] = _docx_bytes([f"paragraph {i}" for i in range(250)])
    result = _crawl(f"{base}/long.docx", "docx-long")
    assert result.status == "ok"
    lines = result.fields["text"].splitlines()
    assert len(lines) == 200
    assert lines[0] == "paragraph 0"
    assert lines[-1] == "paragraph 199"


def test_pdf_header_after_leading_junk_selects_pdf_port():
    assert isinstance(pipeline._extract_port_for(b"\n \x00%PDF-1.7\n"), pipeline.PdfExtractor)
    # Bound: a marker past the 1KiB scan window is not a PDF signal.
    beyond = b"<html>" + b" " * 2000 + b"%PDF-1.7"
    assert not isinstance(pipeline._extract_port_for(beyond), pipeline.PdfExtractor)


def test_pdf_with_leading_newline_extracts_text(body_server):
    routes, base = body_server
    routes["/junk.pdf"] = b"\n" + _pdf_bytes()
    result = _crawl(f"{base}/junk.pdf", "pdf-junk")
    assert result.status == "ok"
    assert "Hello PDF fixture" in result.fields["text"]
