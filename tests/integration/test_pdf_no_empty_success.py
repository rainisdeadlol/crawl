"""L15: PDF two-engine fan; empty text with HTTP 200 is a typed error."""

from __future__ import annotations

import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pymupdf
import pytest

from crawl.adapters.pdf import (
    EmptyPdfTextError,
    PdfError,
    extract_pdf,
    pdfium_text,
    pdfplumber_extract,
)
from crawl.ports import PortError


def _make_pdf(*, text: bool, table: bool = False) -> bytes:
    """Local fixture: no network, generated from PyMuPDF on demand."""
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=220)
    if text:
        page.insert_text((40, 40), "Invoice total 42", fontsize=12)
    if table:
        x0, y0, w, h = 40, 70, 60, 28
        for row in range(3):
            for col in range(3):
                rect = pymupdf.Rect(
                    x0 + col * w, y0 + row * h, x0 + (col + 1) * w, y0 + (row + 1) * h
                )
                page.draw_rect(rect, color=(0, 0, 0), width=0.8)
                page.insert_text((rect.x0 + 5, rect.y0 + 18), f"c{row}{col}", fontsize=9)
    data = doc.tobytes()
    doc.close()
    return data


@pytest.fixture
def table_pdf() -> bytes:
    return _make_pdf(text=True, table=True)


@pytest.fixture
def blank_pdf() -> bytes:
    return _make_pdf(text=False)


@pytest.fixture
def pdf_200(blank_pdf):
    """Serve the blank fixture with a real HTTP 200: success at the wire must
    not become success at extraction."""
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "application/pdf")
            self.send_header("Content-Length", str(len(blank_pdf)))
            self.end_headers()
            self.wfile.write(blank_pdf)

        def log_message(self, format, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}/invoice.pdf"
    yield url
    server.shutdown()
    server.server_close()


def test_two_engine_fan_extracts_text_and_table(table_pdf):
    record = extract_pdf(table_pdf, "http://fixture/invoice.pdf")
    assert "Invoice total 42" in record.text
    assert record.tables, "pdfplumber must contribute tables"
    cells = [cell for table in record.tables for row in table["rows"] for cell in row]
    assert any(cell and cell.startswith("c") for cell in cells)
    # Both engines read the same bytes; the fan's live members changed with
    # PyMuPDF owns text (0 of 25 paired documents gave pdfplumber text
    # where PyMuPDF's was empty), pdfplumber owns tables, its text element is
    # empty by design and the second full-page parse is gone.
    assert pdfium_text(table_pdf)
    assert pdfplumber_extract(table_pdf)[0] == ""


def test_empty_text_with_200_is_typed_error(pdf_200, blank_pdf):
    with urllib.request.urlopen(pdf_200) as response:
        body = response.read()
        assert response.status == 200
    assert body == blank_pdf
    with pytest.raises(EmptyPdfTextError) as excinfo:
        extract_pdf(body, pdf_200)
    assert isinstance(excinfo.value, PortError)
    assert "HTTP 200" in str(excinfo.value)


def test_invalid_pdf_bytes_are_typed_error():
    with pytest.raises(PdfError):
        extract_pdf(b"not a pdf at all", "http://fixture/broken.pdf")
