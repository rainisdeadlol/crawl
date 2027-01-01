"""High-value regressions: recover respects the deadline, source-map
SSRF is guarded, and PDF-to-OCR fallthrough stays typed."""
from __future__ import annotations

import asyncio
from unittest.mock import patch

from crawl import pipeline
from crawl._internal import enrich
from crawl.adapters import pdf


def test_source_maps_never_fetch_private_target():
    """A hostile .map comment must not reach a private address."""
    body = b"<html><body>short</body><!--//# sourceMappingURL=http://127.0.0.1:9/app.map --></html>"
    seen = []

    def recorder(url):
        seen.append(url)
        return "{}"

    with patch.object(pipeline.datamine, "_default_fetch", recorder):
        try:
            asyncio.run(pipeline._augment_from_source_maps(
                {"text": "x"}, body, 1.0
            ))
        except Exception:
            pass
    assert not seen, f"private source map was fetched: {seen}"


def test_pdf_image_falls_through_to_ocr():
    """A JPEG that pdfplumber rejects must still get OCR text."""
    def pymupdf(_data):
        return ""

    def plumber(_data):
        raise RuntimeError("No /Root object!")

    with patch.object(pdf, "pdfium_text", pymupdf), \
         patch.object(pdf, "pdfplumber_extract", plumber), \
         patch.object(pdf, "_ocr_text", lambda _d: "text from image"):
        record = pdf.extract_pdf(b"\xff\xd8fake-jpeg", "https://example.test/logo.png")
    assert "text from image" in record.text


def test_recover_respects_deadline(monkeypatch):
    """A slow embed must not outlive the request's deadline."""
    import time

    import crawl.api as api_mod
    from crawl.api import crawl
    from crawl.ports import FetchRecord
    from crawl.schema import CrawlRequest

    class ThinFetch:
        async def fetch(self, url):
            return FetchRecord(
                url=url, status=200,
                body=b"<html><body>short</body></html>",
                final_url=url,
            )

    recover_calls = []

    async def slow_recover(**kw):
        recover_calls.append(1)
        await asyncio.sleep(1.5)
        return {}

    monkeypatch.setattr(enrich, "recover", slow_recover)
    real_run = pipeline.run

    async def with_fetch(request, ctx, scope, **kwargs):
        return await real_run(request, ctx, scope, fetch_port=ThinFetch(), **kwargs)
    monkeypatch.setattr(api_mod, "run", with_fetch)
    req = CrawlRequest(
        schema_version=1,
        url="https://example.test/slow",
        request_id="deadline-recover",
        deadline_s=0.4,
        cache_mode="bypass",
    )
    started = time.monotonic()
    asyncio.run(crawl(req))
    assert recover_calls, "the deadline probe never exercised recover"
    assert time.monotonic() - started < 1.2, "recover ignored the deadline"
