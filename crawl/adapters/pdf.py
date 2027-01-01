"""PDF extraction: pdfium for text and rendering, pdfplumber for tables, OCR fallback."""

from __future__ import annotations

from io import BytesIO
from typing import Any

from crawl import appconfig
from crawl.ports import ExtractPort, ExtractRecord, PortError


class PdfError(PortError):
    """Neither engine could turn these bytes into a readable PDF."""


class EmptyPdfTextError(PdfError):
    """Valid PDF behind HTTP 200 with no text: a typed error, never success."""


# shortcut: pdfplumber walks every page twice (text + tables) and blows the
# per-URL budget on very large PDFs. PyMuPDF already supplies the text;
# raise this cap when huge documents need their tables.
_PLUMBER_MAX_BYTES = 8_000_000

# Kill switch for the pdf-inspector classifier. Default on when
# the package is importable; set to 0 to force the pre-change emptiness path.
_PDF_INSPECTOR_ENV = "CRAWL_PDF_INSPECTOR"


def pdfium_text(data: bytes) -> str:
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(data)
    try:
        parts = []
        for i in range(len(doc)):
            page = doc[i]
            textpage = page.get_textpage()
            try:
                parts.append(textpage.get_text_range())
            finally:
                textpage.close()
                page.close()
        return "".join(parts)
    finally:
        doc.close()


def pdfplumber_extract(data: bytes) -> tuple[str, list[dict[str, Any]]]:
    """Tables from pdfplumber. The text element is always empty.

    Measured: 0 of 25 documents in the pair test give pdfplumber text while
    PyMuPDF's is empty, so the text fallback was dead output. The empty first
    element keeps the tuple shape the existing pdfplumber monkeypatches use.
    """
    import pdfplumber

    with pdfplumber.open(BytesIO(data)) as document:
        tables = [
            {"rows": table}
            for page in document.pages
            for table in (page.extract_tables() or [])
        ]
    return "", tables


def _ocr_limits() -> tuple[int, int]:
    """The OCR caps (pages, dpi) from the environment, clamped to sane values.

    OCR costs seconds per page: the defaults bound a huge scan inside the
    deadline; CRAWL_OCR_MAX_PAGES / CRAWL_OCR_DPI raise or lower them.
    """
    try:
        pages = int(str(appconfig.value("CRAWL_OCR_MAX_PAGES", "10")))
        dpi = int(str(appconfig.value("CRAWL_OCR_DPI", "200")))
    except ValueError:
        return 10, 200
    return max(1, pages), max(72, min(dpi, 600))


def _ocr_text(
    data: bytes,
    max_pages: int | None = None,
    page_indices: frozenset[int] | None = None,
    dpi: int | None = None,
) -> str:
    """Free OCR fallback for image-only PDFs: pdfium render + tesseract.

    shortcut: the default caps (10 pages, 200 dpi) bound the cost; raise them
    with CRAWL_OCR_MAX_PAGES / CRAWL_OCR_DPI when long scans must be recovered. ``page_indices`` restricts OCR
    to the classifier's scanned pages on a mixed document. Returns "" if
    tesseract is absent.
    """
    import shutil
    import subprocess
    import tempfile

    if shutil.which("tesseract") is None:
        return ""
    import pypdfium2 as pdfium

    env_pages, env_dpi = _ocr_limits()
    max_pages = max_pages if max_pages is not None else env_pages
    dpi = dpi if dpi is not None else env_dpi
    texts: list[str] = []
    ocred = 0
    doc = pdfium.PdfDocument(data)
    try:
        for i in range(len(doc)):
            if page_indices is not None and i not in page_indices:
                continue
            if ocred >= max_pages:
                break
            ocred += 1
            page = doc[i]
            bitmap = page.render(scale=dpi / 72)
            image = bitmap.to_pil()
            with tempfile.NamedTemporaryFile(suffix=".png") as handle:
                image.save(handle.name)
                try:
                    proc = subprocess.run(
                        ["tesseract", handle.name, "stdout"],
                        capture_output=True,
                        text=True,
                        timeout=30,
                    )
                except (OSError, subprocess.TimeoutExpired):
                    continue
                if proc.returncode == 0:
                    texts.append(proc.stdout)
            page.close()
    finally:
        doc.close()
    return "\n".join(texts).strip()


def _recover_text(data: bytes, page_indices: frozenset[int] | None = None) -> str:
    """Bounded OCR fallback for image-only and mixed documents."""
    if page_indices is None:
        return _ocr_text(data)
    return _ocr_text(data, page_indices=page_indices)


def _latched_kind(kind: str, text: str, ocr_pages: frozenset[int]) -> str:
    """Dual-run latch: ignore a classifier verdict the text layer refutes.

    A verdict is only trusted when it agrees with what pdfium actually read.
    A divergence returns 'unknown', which routes through the pre-change
    emptiness path for that document, so a mislabel cannot lose content.
    """
    if kind == "text_based" and not text.strip():
        return "unknown"
    if kind == "scanned" and text.strip():
        return "unknown"
    if kind == "mixed" and not ocr_pages:
        return "unknown"
    return kind


def _pdf_kind(data: bytes, text: str) -> tuple[str, frozenset[int]]:
    """pdf-inspector verdict for the OCR decision, or ('unknown', frozenset()).

    The import stays deferred so a missing package costs no cold start. The
    kill switch, an absent package, a classifier exception, or a latched
    divergence all return 'unknown': exactly the pre-change path.
    """
    inspector = appconfig.value(_PDF_INSPECTOR_ENV, True)
    if inspector is False or str(inspector) == "0":
        return "unknown", frozenset()
    try:
        from pdf_inspector import classify_pdf_bytes
    except ImportError:
        return "unknown", frozenset()
    try:
        result = classify_pdf_bytes(data)
        kind = str(result.pdf_type)
        ocr_pages = frozenset(int(i) for i in result.pages_needing_ocr)
    except Exception:
        return "unknown", frozenset()
    return _latched_kind(kind, text, ocr_pages), ocr_pages


def _pdfium_empty_pages(data: bytes) -> frozenset[int]:
    """Pages where pdfium found no text, for the mixed-document supplement.

    pdf-inspector returns a coarse document label ('image_based' for any
    image-bearing PDF we generated) and flags every page on those documents.
    The measured per-page text layer is what separates the scanned pages from
    the text pages, so the supplement OCRs only the intersection.
    """
    import pypdfium2 as pdfium

    try:
        doc = pdfium.PdfDocument(data)
        try:
            pages: set[int] = set()
            for i in range(len(doc)):
                page = doc[i]
                textpage = page.get_textpage()
                try:
                    if not textpage.get_text_range().strip():
                        pages.add(i)
                finally:
                    textpage.close()
                    page.close()
            return frozenset(pages)
        finally:
            doc.close()
    except Exception:
        return frozenset()


def extract_pdf(data: bytes, url: str = "") -> ExtractRecord:
    """pdfium text, pdfplumber tables, classifier-gated OCR.

    A scanned document skips the pdfplumber walk; a mixed document gets a
    per-page OCR supplement for the classifier's scanned pages. Any
    divergence latches to the pre-change emptiness path for that document.
    """
    try:
        text = pdfium_text(data)
    except Exception as exc:
        raise PdfError(f"pdfium could not read {url or 'PDF'}: {exc}") from exc
    kind, ocr_pages = _pdf_kind(data, text)
    tables: list[dict[str, Any]] = []
    if len(data) <= _PLUMBER_MAX_BYTES and kind != "scanned":
        try:
            _, tables = pdfplumber_extract(data)
        except Exception:
            # An image opened by PyMuPDF has no PDF root, so pdfplumber cannot
            # parse it. OCR below recovers it; a real PDF with PyMuPDF text is
            # still usable without tables.
            pass
    if kind in ("mixed", "image_based") and text.strip() and ocr_pages:
        supplement_pages = _pdfium_empty_pages(data) & ocr_pages
        if supplement_pages:
            supplement = _recover_text(data, page_indices=supplement_pages)
            if supplement:
                text = f"{text}\n{supplement}".strip()
    if not text.strip():
        ocr = _recover_text(data)
        if ocr:
            return ExtractRecord(text=ocr, tables=tables)
        raise EmptyPdfTextError(
            f"empty text for {url or 'PDF'}: pdfium and OCR returned no text; "
            "an HTTP 200 must not become a success record"
        )
    return ExtractRecord(text=text, tables=tables)


class PdfExtractor(ExtractPort):
    """Content-type dispatch hands PDFs here through the extraction port."""

    def extract(self, body: bytes, url: str) -> ExtractRecord:
        return extract_pdf(body, url)
