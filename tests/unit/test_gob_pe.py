from crawl.adapters import gob_pe

URL = "https://www.gob.pe/institucion/pcm/normas-legales/7133522-115-2025-"
PDF = (
    "https://cdn.www.gob.pe/uploads/document/file/8619777/"
    "7133522-decreto-supremo-n-115-2025-pcm.PDF?v=1757422328"
)


def test_parse_exact_document():
    assert gob_pe.parse_document(URL) == "7133522"
    assert gob_pe.parse_document(URL + "?x=1") is None


def test_find_pdf_requires_cdn_and_document_id():
    page = f'<a href="{PDF}">PDF</a>'.encode()
    assert gob_pe.find_pdf(page, "7133522") == PDF
    assert gob_pe.find_pdf(page, "999") is None
    wrong = b'<a href="https://evil.test/7133522.PDF">PDF</a>'
    assert gob_pe.find_pdf(wrong, "7133522") is None
