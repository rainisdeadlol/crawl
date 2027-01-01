"""PDF lane: the pdfplumber text arm is dead output.

Gate evidence: 0 of 25 documents produce plumber text while PyMuPDF's is
empty, so line 96's fallback never fires. The table pass stays.
"""

from __future__ import annotations

import builtins
import sys
import types

import pytest

from crawl.adapters import pdf


class _FakePage:
    def extract_text(self):
        raise AssertionError("pdfplumber text pass must not run")

    def extract_tables(self):
        return [[["a", "b"]]]


class _FakeDoc:
    def __init__(self) -> None:
        self.pages = [_FakePage()]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_pdfplumber_extract_keeps_tables_only(monkeypatch):
    fake = types.SimpleNamespace(open=lambda stream: _FakeDoc())
    monkeypatch.setitem(sys.modules, "pdfplumber", fake)
    text, tables = pdf.pdfplumber_extract(b"%PDF-1.4")
    assert text == ""
    assert tables == [{"rows": [["a", "b"]]}]


def test_plumber_text_no_longer_fills_for_pymupdf(monkeypatch):
    monkeypatch.setattr(pdf, "pdfium_text", lambda data: "")
    monkeypatch.setattr(
        pdf, "pdfplumber_extract", lambda data: ("plumber only text", [{"rows": []}])
    )
    monkeypatch.setattr(pdf, "_ocr_text", lambda data: "ocr text")
    rec = pdf.extract_pdf(b"%PDF-1.4", "https://example.test/scan.pdf")
    assert rec.text == "ocr text"
    assert rec.tables == [{"rows": []}]


def test_pdfium_text_and_tables_still_ship(monkeypatch):
    monkeypatch.setattr(pdf, "pdfium_text", lambda data: "pymupdf body")
    monkeypatch.setattr(
        pdf, "pdfplumber_extract", lambda data: ("discarded", [{"rows": [["x"]]}])
    )
    rec = pdf.extract_pdf(b"%PDF-1.4", "https://example.test/doc.pdf")
    assert rec.text == "pymupdf body"
    assert rec.tables == [{"rows": [["x"]]}]


def test_empty_after_both_engines_still_typed_error(monkeypatch):
    monkeypatch.setattr(pdf, "pdfium_text", lambda data: "")
    monkeypatch.setattr(pdf, "pdfplumber_extract", lambda data: ("", []))
    monkeypatch.setattr(pdf, "_ocr_text", lambda data: "")
    with pytest.raises(pdf.EmptyPdfTextError):
        pdf.extract_pdf(b"%PDF-1.4", "https://example.test/blank.pdf")


# --- pdf-inspector as classifier, dual-run latch ---


def test_classifier_off_switch_never_imports(monkeypatch):
    monkeypatch.setenv("CRAWL_PDF_INSPECTOR", "0")
    attempted: list[str] = []
    real_import = builtins.__import__

    def spy(name, *args, **kwargs):
        if name == "pdf_inspector":
            attempted.append(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", spy)
    assert pdf._pdf_kind(b"%PDF-1.4", "text layer") == ("unknown", frozenset())
    assert attempted == []


def test_classifier_missing_package_falls_back(monkeypatch):
    monkeypatch.delenv("CRAWL_PDF_INSPECTOR", raising=False)
    real_import = builtins.__import__

    def deny(name, *args, **kwargs):
        if name == "pdf_inspector":
            raise ModuleNotFoundError("pdf_inspector is not installed")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", deny)
    assert pdf._pdf_kind(b"%PDF-1.4", "text layer") == ("unknown", frozenset())


def test_latch_rejects_divergent_verdicts():
    assert pdf._latched_kind("text_based", "", frozenset()) == "unknown"
    assert pdf._latched_kind("scanned", "has text", frozenset()) == "unknown"
    assert pdf._latched_kind("mixed", "text", frozenset()) == "unknown"
    assert pdf._latched_kind("text_based", "text", frozenset()) == "text_based"
    assert pdf._latched_kind("scanned", "", frozenset()) == "scanned"
    assert pdf._latched_kind("mixed", "text", frozenset({1})) == "mixed"


def test_scanned_kind_skips_plumber(monkeypatch):
    monkeypatch.setattr(pdf, "_pdf_kind", lambda data, text: ("scanned", frozenset()))
    monkeypatch.setattr(pdf, "pdfium_text", lambda data: "")

    def forbidden(data):
        raise AssertionError("pdfplumber must not run on a scanned PDF")

    monkeypatch.setattr(pdf, "pdfplumber_extract", forbidden)
    monkeypatch.setattr(pdf, "_ocr_text", lambda data, max_pages=10, page_indices=None: "ocr words")
    rec = pdf.extract_pdf(b"%PDF-1.4", "https://example.test/scan.pdf")
    assert rec.text == "ocr words"


def test_mixed_kind_supplements_ocr_pages(monkeypatch):
    # 'image_based' is what pdf-inspector 1.27.1 returns for an image-bearing
    # PDF; both labels route through the supplement path.
    monkeypatch.setattr(
        pdf, "_pdf_kind", lambda data, text: ("image_based", frozenset({0, 1}))
    )
    monkeypatch.setattr(pdf, "pdfium_text", lambda data: "text page words")
    monkeypatch.setattr(pdf, "pdfplumber_extract", lambda data: ("", [{"rows": []}]))
    monkeypatch.setattr(pdf, "_pdfium_empty_pages", lambda data: frozenset({1}))
    seen: dict[str, object] = {}

    def fake_ocr(data, max_pages=10, page_indices=None):
        seen["page_indices"] = page_indices
        return "scanned page words"

    monkeypatch.setattr(pdf, "_ocr_text", fake_ocr)
    rec = pdf.extract_pdf(b"%PDF-1.4", "https://example.test/mixed.pdf")
    assert "text page words" in rec.text
    assert "scanned page words" in rec.text
    assert seen["page_indices"] == frozenset({1})  # empty AND flagged


def test_text_based_kind_matches_classifier_off(monkeypatch):
    monkeypatch.setattr(pdf, "pdfium_text", lambda data: "same text")
    monkeypatch.setattr(pdf, "pdfplumber_extract", lambda data: ("", [{"rows": [["t"]]}]))

    def no_ocr(data, max_pages=10, page_indices=None):
        raise AssertionError("OCR must not run on a text PDF")

    monkeypatch.setattr(pdf, "_ocr_text", no_ocr)
    monkeypatch.setattr(pdf, "_pdf_kind", lambda data, text: ("text_based", frozenset()))
    on = pdf.extract_pdf(b"%PDF-1.4", "https://example.test/doc.pdf")
    monkeypatch.setattr(pdf, "_pdf_kind", lambda data, text: ("unknown", frozenset()))
    off = pdf.extract_pdf(b"%PDF-1.4", "https://example.test/doc.pdf")
    assert on.text == off.text == "same text"
    assert on.tables == off.tables


def test_real_classifier_labels_generated_kinds(monkeypatch):
    pytest.importorskip("pdf_inspector")
    monkeypatch.delenv("CRAWL_PDF_INSPECTOR", raising=False)
    import pymupdf

    text_doc = pymupdf.open()
    text_doc.new_page().insert_text((72, 72), "text page")
    text_pdf = text_doc.tobytes()
    text_doc.close()

    scan_doc = pymupdf.open()
    source = pymupdf.open()
    source.new_page().insert_text((72, 72), "scan me")
    pix = source[0].get_pixmap(dpi=96, colorspace=pymupdf.csGRAY)
    page = scan_doc.new_page(width=pix.width, height=pix.height)
    page.insert_image(page.rect, stream=pix.tobytes("png"))
    source.close()
    scan_pdf = scan_doc.tobytes()
    scan_doc.close()

    mixed_doc = pymupdf.open()
    mixed_doc.new_page().insert_text((72, 72), "text page")
    page = mixed_doc.new_page(width=pix.width, height=pix.height)
    page.insert_image(page.rect, stream=pix.tobytes("png"))
    mixed_pdf = mixed_doc.tobytes()
    mixed_doc.close()

    assert pdf._pdf_kind(text_pdf, pdf.pdfium_text(text_pdf))[0] == "text_based"
    kind, pages = pdf._pdf_kind(scan_pdf, pdf.pdfium_text(scan_pdf))
    assert kind == "scanned"
    kind, pages = pdf._pdf_kind(mixed_pdf, pdf.pdfium_text(mixed_pdf))
    # 1.27.1 labels any image-bearing PDF 'image_based' and flags every page;
    # a future 'mixed' label must keep routing through the supplement.
    assert kind in ("mixed", "image_based")
    assert pages
    assert pdf._pdfium_empty_pages(mixed_pdf) == frozenset({1})
