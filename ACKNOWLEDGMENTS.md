# Acknowledgments

/crawl would not exist without these projects. Go give them some love.

## Built on

| Project | License | What it does here |
|---|---|---|
| [trafilatura](https://github.com/adbar/trafilatura) | Apache-2.0 | the extraction floor |
| [rs-trafilatura](https://github.com/Murrough-Foley/rs-trafilatura) | MIT OR Apache-2.0 | the WCXB benchmark author's engine, measured against crawl in the extraction survey (60-page WCXB dev sample: 0.9087 vs crawl's 0.9308) |
| [html2text](https://github.com/Alir3z4/html2text) | GPL-3.0-or-later | WebMainBench's canonical markdown converter, opt-in via the `[wmb]` extra and `CRAWL_WMB_MD_MODE=official_h2t`; never bundled and never imported on the default path |
| [lxml](https://lxml.de/) | BSD-3-Clause | fast, forgiving HTML parsing |
| [curl_cffi](https://github.com/lexiforest/curl_cffi) | MIT | Chrome-grade HTTP fingerprints |
| [patchright](https://github.com/Kaliiiiiiiiii-Vinyzu/patchright) | Apache-2.0 | hardened Playwright for rendering |
| [pypdfium2](https://github.com/pypdfium2-team/pypdfium2) | Apache-2.0 / BSD-3-Clause | PDF text and page rendering |
| [pdfplumber](https://github.com/jsvine/pdfplumber) | MIT | PDF tables |
| [pebble](https://github.com/noxdafox/pebble) | LGPL-3.0 | process pools with hard timeouts |
| [diskcache](https://github.com/grantjenks/python-diskcache) | Apache-2.0 | the cache and replay store |
| [tesseract](https://github.com/tesseract-ocr/tesseract) | Apache-2.0 | OCR for image-only PDFs |

Adapted source (not dependencies; the vendored functions keep the original
projects' licenses and are credited at the call site):

- [extruct](https://github.com/scrapinghub/extruct) (BSD-3-Clause, Scrapinghub):
  the staged JSON-LD repair chain in `crawl/_internal/structured.py`
  (`_repair_escapes`, framing strip, `_repair_quotes`, leading-values decode).
- [jstyleson](https://github.com/linjackson78/jstyleson) (MIT): the string-aware
  JS-comment stripper feeding that chain.

External companion (operator-built, not a Python dependency): the optional
wreq fetch sidecar (`CRAWL_WREQ_SOCKET`) runs a daemon built on
[wreq](https://github.com/0x676e67/wreq) and
[wreq-util](https://github.com/0x676e67/wreq-util) (both Apache-2.0): a
Chrome-shaped HTTP client in Rust. The daemon binary is not bundled; the
Python side in `crawl/_internal/wreq_sidecar.py` is this project's own code.

Smaller libraries: [aiolimiter](https://github.com/mjpieters/aiolimiter) (rate
limits), [cssselect](https://github.com/scrapy/cssselect) (CSS selectors),
[python-lolhtml](https://github.com/Jayson-Fong/python-lolhtml) (streaming
HTML rewriting), [orjson](https://github.com/ijl/orjson) (fast JSON
output; MPL-2.0/Apache-2.0/MIT, the stdlib fallback keeps the CLI
working without it), [zstandard](https://github.com/indygreg/python-zstandard)
(the cache compression backend on Python < 3.14; BSD-3-Clause), and
[pdf-inspector](https://github.com/firecrawl/pdf-inspector)
(scanned-page detection).

## Benchmarks and research

- [TRACE](https://context.dev): the extraction sweep our benchmark page
  reports on.
- WCXB (Murrough Foley, 2026, CC-BY-4.0): the WebContentExtraction split used
  for extraction-quality measurement.
- [WebMainBench](https://github.com/OpenDataLab) (OpenDataLab, Apache-2.0) :
  large-scale content-extraction evaluation.
- [donsetch](https://github.com/dondai44423) (AGPL-3.0): the charset-handling
  analysis shaped how this project handles mislabeled headers and CJK
  decoding. No donsetch code ships in this repository.

Their licenses are theirs alone; crawl is Apache-2.0 and does not relicense
anything. Legal detail lives in [NOTICE](NOTICE), and the licensing policy
gate runs in CI. Tooling: [uv](https://docs.astral.sh/uv/),
[ruff](https://docs.astral.sh/ruff/), [pytest](https://docs.pytest.org/),
[hatchling](https://hatch.pypa.io/), GitHub Actions.
