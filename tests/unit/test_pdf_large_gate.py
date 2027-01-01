"""Large PDFs must not hang the pdfplumber pass."""


def test_large_pdf_skips_pdfplumber(monkeypatch):
    from crawl.adapters import pdf

    monkeypatch.setattr(pdf, "pdfium_text", lambda data: "pymupdf body")
    called = []

    def forbidden(data):
        called.append(1)
        raise AssertionError("pdfplumber must not run on a large PDF")

    monkeypatch.setattr(pdf, "pdfplumber_extract", forbidden)
    rec = pdf.extract_pdf(b"x" * 9_000_000, "https://example.test/big.pdf")
    assert rec.text == "pymupdf body"
    assert not called


def test_small_pdf_still_uses_pdfplumber_tables(monkeypatch):
    from crawl.adapters import pdf

    monkeypatch.setattr(pdf, "pdfium_text", lambda data: "pymupdf body")
    monkeypatch.setattr(pdf, "pdfplumber_extract", lambda data: ("", [{"rows": [["a", "b"]]}]))
    rec = pdf.extract_pdf(b"x" * 100, "https://example.test/small.pdf")
    assert rec.tables == [{"rows": [["a", "b"]]}]
