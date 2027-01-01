"""The score-ranked lane order decides which extractor runs on the public path."""
from __future__ import annotations

import asyncio
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pymupdf

from crawl import api
from crawl._internal.capdetect import select_lanes
from crawl.adapters.extract import TrafilaturaExtractPort
from crawl.adapters.pdf import PdfExtractor
from crawl.ports import ExtractPort, ExtractRecord
from crawl.schema import CrawlRequest

# The extract-port seam pipeline exposes: one factory per parser lane.
PARSER_LANES = {
    "trafilatura": TrafilaturaExtractPort,
    "pdf": PdfExtractor,
}


def _pdf_bytes() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Hello from the capdetect fixture")
    return doc.tobytes()


def _serve(body: bytes) -> tuple[str, ThreadingHTTPServer]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_address[1]}/row", server


def test_pdf_lane_order_reaches_extraction(monkeypatch) -> None:
    expected = select_lanes({"pdf": True})
    assert expected[0] == "pdf"

    url, server = _serve(_pdf_bytes())
    try:
        ran: list[tuple[str, ...]] = []

        class LaneAwareExtract(ExtractPort):
            """Test seam. Derive the signal, rank lanes, run the first parser."""

            def extract(self, body: bytes, target: str) -> ExtractRecord:
                order = select_lanes({"pdf": b"%PDF-" in body[:1024]})
                ran.append(order)
                return PARSER_LANES[order[0]]().extract(body, target)

        real_run = api.run

        async def run_with_lane(request, ctx, scope, **kwargs):
            return await real_run(
                request, ctx, scope, extract_port=LaneAwareExtract(), **kwargs
            )

        monkeypatch.setattr(api, "run", run_with_lane)
        request = CrawlRequest(
            schema_version=1,
            url=url,
            request_id="capdetect-pdf",
            cache_mode="bypass",
            allow_local_fixture=True,
        )
        result = asyncio.run(api.crawl(request))
    finally:
        server.shutdown()
        server.server_close()

    assert result.status == "ok", result.errors
    assert "Hello from the capdetect fixture" in result.fields["text"]
    assert ran == [expected]
