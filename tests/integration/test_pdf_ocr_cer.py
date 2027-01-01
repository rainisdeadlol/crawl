"""Bounded-tesseract OCR quality: CER holds on a degraded scanned fixture.

The fixture is built degraded on purpose (skew, JPEG q35, seeded paper grain)
so a broken render or a bad dpi lands above the gate. pdfium's 200dpi render
measured 0.0217 CER here (the old pymupdf render sat near 0.12); the bound
pins that quality so a renderer regression fails loudly. Only the real-engine
test is gated on the tesseract binary; everything else runs hermetic.
"""

from __future__ import annotations

import random
import shutil
import unicodedata
from io import BytesIO

import pymupdf
import pytest
from PIL import Image, ImageFilter

from crawl.adapters import pdf

GROUND_TRUTH = "SCANNED SENTINEL 9912 PAGE 013/79 ARCHIVE 1933"

needs_tesseract = pytest.mark.skipif(
    shutil.which("tesseract") is None, reason="tesseract is not installed"
)


def _degraded_scanned_pdf() -> bytes:
    """Skew, JPEG q35 and seeded paper grain: deterministic, non-trivial CER."""
    src = pymupdf.open()
    page = src.new_page(width=520, height=90)
    page.insert_text((16, 52), GROUND_TRUTH, fontsize=9)
    pix = page.get_pixmap(dpi=96, alpha=False)
    src.close()
    image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    image = image.rotate(4.0, expand=True, fillcolor=(255, 255, 255))
    rng = random.Random(7)
    noise = Image.new("L", image.size)
    noise.putdata([rng.randrange(190, 256) for _ in range(image.width * image.height)])
    image = Image.blend(image, noise.convert("RGB"), 0.35).filter(ImageFilter.GaussianBlur(0.5))
    buf = BytesIO()
    image.save(buf, format="JPEG", quality=35)
    buf.seek(0)
    raster = Image.open(buf).convert("RGB")
    png = BytesIO()
    raster.save(png, format="PNG")
    doc = pymupdf.open()
    out = doc.new_page(width=raster.width, height=raster.height)
    out.insert_image(pymupdf.Rect(0, 0, raster.width, raster.height), stream=png.getvalue())
    data = doc.tobytes()
    doc.close()
    return data


def _cer(hypothesis: str, reference: str) -> float:
    hyp = " ".join(unicodedata.normalize("NFKC", hypothesis).split())
    ref = " ".join(unicodedata.normalize("NFKC", reference).split())
    if not ref:
        return 0.0 if not hyp else 1.0
    prev = list(range(len(ref) + 1))
    for i, hc in enumerate(hyp, 1):
        cur = [i]
        for j, rc in enumerate(ref, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (hc != rc)))
        prev = cur
    return prev[-1] / len(ref)


@needs_tesseract
def test_scanned_fixture_holds_cer():
    data = _degraded_scanned_pdf()
    text = pdf._ocr_text(data)
    cer = _cer(text, GROUND_TRUTH)
    print(f"CER={cer:.4f}")
    print(f"text={text!r}")
    assert "SENTINEL" in text.upper()
    # pdfium's 200dpi render measured 0.0217 on this fixture (the pymupdf
    # render sat near 0.12). The bound pins that quality: a renderer or dpi
    # regression back to the old level fails this gate loudly.
    assert cer <= 0.05
