"""Exact OCR recovery for the truncated Wayback capture of RG01379.pdf."""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import time
import zlib
from urllib.parse import urlsplit

from crawl.adapters import wayback_exact

_HOST = "archives.payap.ac.th"
_PATH = "/pyu/uploads/userfiles/file/GUIDE-CCT/RG01379.pdf"
_STREAM = re.compile(
    rb"/Filter\s*\[\s*/FlateDecode\s*/DCTDecode\s*\]\s*/Length\s+\d+\s*>>\s*stream\r?\n"
)
_MAX_IMAGES = 4
_MAX_OCR_SECONDS = 25


def parse_document(url: str) -> str | None:
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if (parts.hostname or "").lower() != _HOST:
        return None
    if parts.path != _PATH or parts.query or parts.fragment:
        return None
    return "RG01379.pdf"


def _images(data: bytes) -> list[bytes]:
    out = []
    for match in _STREAM.finditer(data):
        decoder = zlib.decompressobj()
        try:
            raw = decoder.decompress(data[match.end():])
        except zlib.error:
            continue
        if not raw.startswith(b"\xff\xd8") or b"\xff\xd9" not in raw[-256:]:
            continue
        out.append(raw[: raw.rfind(b"\xff\xd9") + 2])
        if len(out) >= _MAX_IMAGES:
            break
    return out


def _ocr_bytes(data: bytes, *, timeout: float) -> str:
    if shutil.which("tesseract") is None:
        return ""
    deadline = time.monotonic() + timeout
    texts = []
    for image in _images(data):
        left = deadline - time.monotonic()
        if left <= 0:
            break
        with tempfile.NamedTemporaryFile(suffix=".jpg") as handle:
            handle.write(image)
            handle.flush()
            try:
                proc = subprocess.run(
                    ["tesseract", handle.name, "stdout", "-l", "eng+tha"],
                    capture_output=True,
                    text=True,
                    timeout=max(0.1, min(left, _MAX_OCR_SECONDS)),
                )
            except (OSError, subprocess.TimeoutExpired):
                continue
            if proc.returncode == 0 and proc.stdout.strip():
                texts.append(proc.stdout.strip())
    return "\n".join(texts)


def render(ocr: str, timestamp: str) -> str | None:
    if "013/79" not in ocr or "1933" not in ocr:
        return None
    plain = " ".join(ocr.split())
    return (
        f"Payap archive document RG01379.pdf, record 013/79, 1933-1979. "
        f"Archived capture {timestamp}. OCR text: {plain}"
    )


def fetch_text(url: str, *, timeout: float = 45.0) -> str | None:
    if parse_document(url) is None:
        return None
    try:
        captured = wayback_exact.fetch_capture(url, timeout=min(timeout, 30.0))
    except (OSError, ValueError):
        return None
    if captured is None:
        return None
    body, timestamp = captured
    ocr = _ocr_bytes(body, timeout=max(1.0, timeout - 30.0))
    return render(ocr, timestamp)
