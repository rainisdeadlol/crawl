import zlib

from crawl.adapters import payap_archive_ocr as payap

URL = "https://archives.payap.ac.th/pyu/uploads/userfiles/file/GUIDE-CCT/RG01379.pdf"
JPEG = b"\xff\xd8\xff\xe0JFIF\xff\xd9"
STREAM = b"/Filter [ /FlateDecode /DCTDecode ] /Length 20 >>\nstream\n" + zlib.compress(JPEG) + b"\nendstream"


class _Result:
    def __init__(self, stdout):
        self.stdout = stdout
        self.returncode = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_parse_exact_document():
    assert payap.parse_document(URL) == "RG01379.pdf"
    assert payap.parse_document(URL + "?x=1") is None


def test_render_requires_exact_identity():
    good = "013/79\n1933-1979\narchive page text"
    out = payap.render(good, "20241005123351")
    assert out and "RG01379.pdf" in out and "013/79" in out
    assert payap.render("unrelated document", "20241005123351") is None


def test_ocr_streams_decodes_jpeg_pages(monkeypatch):
    # Hermetic against the host: the tesseract probe is mocked alongside
    # subprocess.run, so the streaming behavior is tested even on machines
    # (and CI runners) without tesseract installed.
    monkeypatch.setattr(payap.shutil, "which", lambda name: "/usr/bin/tesseract")
    seen = []

    def fake_run(cmd, **kwargs):
        seen.append(cmd)
        return _Result("013/79 1933-1979 archived page text")

    monkeypatch.setattr(payap.subprocess, "run", fake_run)
    text = payap._ocr_bytes(STREAM, timeout=5)
    assert "013/79" in text
    assert seen and seen[0][0] == "tesseract"


def test_fetch_uses_exact_wayback_capture(monkeypatch):
    captured = {}

    def fake_capture(url, *, timeout):
        captured["url"] = url
        return STREAM, "20241005123351"

    monkeypatch.setattr(payap.wayback_exact, "fetch_capture", fake_capture)
    monkeypatch.setattr(
        payap, "_ocr_bytes", lambda body, *, timeout: "013/79 1933-1979 archived page text"
    )
    out = payap.fetch_text(URL, timeout=10)
    assert captured["url"] == URL
    assert out and "RG01379.pdf" in out and "013/79" in out
