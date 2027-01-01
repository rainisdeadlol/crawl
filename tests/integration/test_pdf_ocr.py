import shutil

import pymupdf
import pytest

from crawl.adapters.pdf import extract_pdf

pytestmark = pytest.mark.skipif(
    shutil.which("tesseract") is None, reason="tesseract is not installed"
)


def _image_only_pdf(text: str) -> bytes:
    # Render the text to an image, then build a PDF that contains ONLY that image
    # (no text layer), so PyMuPDF and pdfplumber both return empty and OCR must run.
    src = pymupdf.open()
    page = src.new_page(width=420, height=100)
    page.insert_text((20, 55), text, fontsize=22)
    img = page.get_pixmap(dpi=150).tobytes("png")
    src.close()

    doc = pymupdf.open()
    out = doc.new_page(width=420, height=100)
    out.insert_image(pymupdf.Rect(0, 0, 420, 100), stream=img)
    data = doc.tobytes()
    doc.close()
    return data


def test_image_only_pdf_recovered_by_ocr():
    data = _image_only_pdf("OCR RECOVERY TEST")
    record = extract_pdf(data, "https://example.test/scanned.pdf")
    assert "RECOVERY" in record.text.upper()


def test_text_pdf_does_not_need_ocr():
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Normal text layer")
    data = doc.tobytes()
    doc.close()
    record = extract_pdf(data, "https://example.test/text.pdf")
    assert "Normal text layer" in record.text
