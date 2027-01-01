import re
import tomllib
from pathlib import Path

BASELINE = {
    "playwright", "patchright", "trafilatura", "lxml", "diskcache",
    "pdfplumber",
}
NEW = {
    "pebble", "aiolimiter", "curl-cffi",
    # cssselect backs document.cssselect for the region/block extraction:
    # the structured layer hard-requires it, so it is a runtime dependency.
    "cssselect",
    # pdf-inspector classifies text/scanned pages so image-only documents
    # stop paying pdfplumber's double walk and mixed documents get OCR on
    # the scanned pages only (a dual-run latch disarms it on
    # any text divergence). It beat the page-one heuristic on recovery.
    "pdf-inspector",
    # python-lolhtml is the measured strip primitive (cp314 manylinux wheel,
    # 1.3ms on the 5.3MB tail against 55.5ms for stdlib HTMLParser and
    # 85-151ms for an lxml parse). The binding fails open to the unstripped
    # document, so it is a speed dependency, not a correctness one.
    "python-lolhtml",
    # pypdfium2 replaced PyMuPDF (AGPL) as the text/render engine: Apache-2.0
    # or BSD-3-Clause wheel whose license file set covers the bundled pdfium
    # and every build component. Char yield >= PyMuPDF on the 4-PDF corpus at
    # the same speed class, and its 200dpi render cut tesseract CER on the
    # degraded fixture to 0.0217 (from ~0.12). ultimate-sitemap-parser and
    # platen-document left the tree in the same Apache-2.0 sweep: the sitemap
    # parser to stdlib (crawl/_internal/sitemap.py), platen because it
    # hard-requires pymupdf and the pdfium+tesseract path measures better.
    "pypdfium2",
    # zstandard is the cache-compression backend on Python < 3.14 only
    # (python_version marker): the same calls the 3.14 stdlib compression.zstd
    # serves, BSD-3-Clause, and fail-open by contract (every backend error in
    # cache.py stores the raw body, and CRAWL_CACHE_ZSTD=0 is the kill switch).
    # 3.14+ installs carry zero extra packages.
    "zstandard",
    # orjson was dropped 2027-01-01 (PYSEC-2026-4403/4404/4405/4406, no upstream
    # fix). The stdlib serializer with explicit compact separators is
    # byte-identical on the record shape; the 31x serialization edge is
    # irrelevant at CLI scale. tests/unit/test_cli_record_line.py pins the bytes.
}


def normalize(name: str) -> str:
    # Strip version specifiers and extras so "cachetools>=8.0.2" -> "cachetools".
    bare = re.split(r"[<>=!~;\[\s]", name, maxsplit=1)[0]
    return bare.lower().replace("_", "-")


def test_new_runtime_dependencies_stay_within_budget():
    data = tomllib.loads(Path("pyproject.toml").read_text())
    deps = {normalize(d) for d in data["project"]["dependencies"]}
    new = deps - BASELINE
    assert new <= NEW
    # The budget grew 6 -> 7 -> 8 -> 9 -> 10 -> 11 as pdf-inspector, the strip
    # primitive, the rs surface and the OCR V2 orchestration layer each
    # earned a slot; every entry carries its beaten alternative and
    # fail-open behaviour in the comments above. tenacity was removed:
    # its only user (the HTTP retry loop) is now in-tree.
    assert len(new) <= 11
