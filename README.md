# crawl

**One URL in, one JSON line out.**

![crawl: one thin static page fully extracted in 4.0 ms, median of repeated runs; real CLI output on the right. Runs on your machine, no hosted service](docs/assets/attention-poster.png)

crawl turns HTML, PDFs, DOCX, JavaScript-rendered pages and public archives
into structured JSON: text, Markdown, links, tables and metadata. Rate
limiting, retries, a replay cache and an SSRF guard run in the same process.
There is no hosted service and no account.

![crawl benchmark results with their conditions: TRACE v6 status access 92.74% fresh-only, 96.11% judge-verified with the then-default enrichment lanes; WebContentExtraction 0.8619 F1 on 372 dev-exclusive pages; 4.0 ms thin page, 340 URLs/s warm batch](docs/assets/benchmarks.png)

Every number carries its conditions: [Benchmarks](#benchmarks).

## Install

Python 3.12, 3.13 or 3.14, Linux only. Three names, one thing: the CLI and
the Python import are both `crawl`, and the distribution you install is
`slash-crawl` on PyPI.

```bash
uv tool install slash-crawl          # puts the CLI on your PATH
pip install slash-crawl              # for the Python API: import crawl
```

`uv tool install` exposes only the CLI; the Python API needs a pip install
into the interpreter that imports it. Uninstall with
`uv tool uninstall slash-crawl`.

### JavaScript rendering

Pages that need a browser get a typed error carrying the install command:

```bash
uv tool install "slash-crawl[render]"
patchright install chromium   # downloads the browser binary the render uses
```

`patchright` is a Playwright fork. No other feature needs a browser.

## Usage

```bash
crawl https://example.com
```

One JSON line per page on stdout (abridged real output):

```json
{"url": "https://example.com", "status": "ok", "fields": {"links": ["https://iana.org/help/example-domains"], "title": "Example Domain", "text": "This domain is for use in documentation examples ...", "markdown": "This domain is for use in documentation examples ...", "tables": [], "http_status": 200, "page_type": "static"}, "errors": []}
```

The top level is always `url`, `status`, `fields`, `errors`. Exit code 0
means every URL succeeded. Failed results retry once; DNS failures do not.

```bash
crawl https://a.example https://b.example --workers 4
crawl https://example.com --frontier 50 --depth 1   # follow links one round
crawl https://example.com --mode content
```

| Mode | Output |
|---|---|
| `full` (default) | every field |
| `content` | title, text, metadata: the smallest useful payload |
| `structured` | JSON-LD, microdata, tables |
| `metadata` | title, dates, authors, links |
| `changes` | field-level diff against your last crawl of the same URL |
| `digest` | compact change report, read from the cache without crawling |

### Python API

```python
import asyncio
from crawl import crawl, crawl_many, crawl_frontier
from crawl.schema import CrawlRequest

request = CrawlRequest(schema_version=1, url="https://example.com", request_id="r1")
result = asyncio.run(crawl(request))
print(result.status, result.fields["title"])
```

The import needs `pip install git+https://github.com/rainisdeadlol/crawl`;
`uv tool install` exposes only the CLI. Batch workers use `forkserver`, so
scripts need the `if __name__ == "__main__"` guard.

## What it handles

- JavaScript pages: Next, Nuxt, Astro and Remix expose route data in the
  first response, so most pages extract without launching a browser; the
  rest get a real render.
- PDFs: pdfium for text and rendering, pdfplumber for tables, tesseract OCR
  for image pages. A 200 with no text anywhere is a typed error, never a
  silent empty result.
- Fifty-plus known-hard sites (journals, archives, charts, sports, public
  APIs) have dedicated parsers keyed to the page's own content; everything
  else goes through the general extractor.
- Archives: Wayback by default, archive.today and Common Crawl opt-in.
  Archived rows say so and are never labeled live.
- The cache replays the extraction for unchanged pages (schema, expiry and
  body hash checked before replay), and `--mode changes` diffs against your
  last crawl.
- Batches carry per-URL deadlines: a crashed worker fails its own URL and
  the batch survives.

One real run across thirteen hard pages, failures included:
[docs/gallery.md](docs/gallery.md).

## Benchmarks

| Benchmark | crawl | Reference point | Conditions |
|---|---|---|---|
| Extraction speed (thin/medium/large pages) | **4.0 / 6.3 / 30.6 ms** per page; **213-345 pages/s** in a warm 4-worker batch of 16 medium pages | cold CLI start: 316 ms | warm-process medians, one machine, reused worker pool; batch range spans two measurement days |
| Extraction fidelity (60-page WCXB dev) | **93.1%** | readabilipy 91.4%, rs-trafilatura 90.9%, readability-lxml 86.1% | same sample, same machine |
| TRACE v6 (2,494 pages) | **92.74%** status access fresh-only; **96.11%** judge-verified with the then-default enrichment lanes | the official judge, page access: 96.0% | the enriched run ties the judge (McNemar p=0.77); one frozen sample, not a rank |
| WebContentExtraction (372 test pages absent from dev) | **0.8619** text macro F1 | the benchmark author's rs-trafilatura: 0.903 on the full 511-page split | dataset's unmodified `evaluate.py`, zero extraction failures |

Conditions that matter:

- Speed was measured on the development install; wheel installs run the same
  extraction path, 2.5% slower on a 300 KB page in a paired run. Pages/s =
  web pages fully extracted per second. The batch range covers four warm
  4-worker runs of the same 16 medium pages on two days (340/345 on
  2026-12-24, 227/213 on 2027-01-01): the spread is machine load, not code,
  and the machine is a well-used laptop. You could probably get a higher
  number :)
  Artifacts: `bench/results/20261224-pre-publish.json`,
  `bench/results/20270101-audit-recheck.json`.
- The fidelity ranking on the same sample: readabilipy 91.4%, rs-trafilatura
  90.9%, readability-lxml 86.1%, justext 84.8%, boilerpy3 82.7%, extractous
  80.1%, goose3 79.9%. Raw rows: `bench/results/arsenal-c-ecosystem.json`.
- The WCXB test split reuses 139 of its 511 pages from dev (the tuning set),
  so the honest number scores only the 372 pages absent from dev. Scorer:
  `bench/wcxb_clean_test.py`, raw rows:
  `bench/results/20261231-wcxb-clean-test.json`.
- Quality is strongest on articles and documentation, weakest on product,
  listing and collection pages.
- Full figures per configuration: [docs/benchmarks.md](docs/benchmarks.md).

## How it compares

| | crawl | [Firecrawl](https://github.com/firecrawl/firecrawl) | [Crawl4AI](https://github.com/unclecode/crawl4ai) | [Scrapy](https://github.com/scrapy/scrapy) |
|---|---|---|---|---|
| Shape | local CLI + Python library | hosted API, self-host server | Python library, Docker server, cloud | framework you run yourself |
| License | Apache-2.0 | AGPL-3.0 core, MIT SDKs | Apache-2.0 | BSD-3-Clause |
| Markdown output | Yes | Yes | Yes | feed exports, not a field |
| Anti-bot | Chrome TLS shape + browser render, no managed service | managed in the cloud | stealth modes | none built in |
| Price | Free | free tier, then $16/mo | free tier, then $10/mo | Free |

## Configuration

Settings resolve in this order: CLI flags, environment variables,
`crawl.toml`, defaults. The file is found at `./crawl.toml`, then
`~/.config/crawl/config.toml`; `--config PATH` overrides both, first file
found wins. Unknown keys fail `--check-config`. `--print-config` prints the
effective values with source tags and redacts secrets.

Defaults worth knowing:

- The SSRF guard resolves every hop and refuses private addresses. Local
  fixtures need `--allow-local-fixture`.
- No proxy and no challenge solver unless you configure one. Third-party
  recovery lanes (keenable.ai, Bing news snippets, keyless Firecrawl,
  archive.today, Common Crawl) are opt-in; enabling one sends your target
  URL to that service. Wayback archive recovery is on by default, and
  archived rows say so.
- Fully offline run: `CRAWL_FRESH_ONLY=1` skips every archive and recovery
  lane (Wayback included) and fetches fresh only. `CRAWL_FORGE_ARCHIVE=0`
  additionally disables forge-archive recovery on its own.
- PDF rows carry text and tables; image pages go through tesseract OCR
  (10 pages per PDF at 200 dpi by default, both configurable).
- The cache lives at `$TMPDIR/crawl-cache`.

Common variables:

| Variable | Effect |
|---|---|
| `CRAWL_CACHE_DIR` | Cache directory |
| `CRAWL_ARCHIVE_TODAY=1` | Enable archive.today recovery |
| `CRAWL_CC_REPLAY=1` | Enable Common Crawl WARC recovery |
| `CRAWL_PROXY_URL` | HTTP proxy (empty by default) |
| `CRAWL_KEENABLE_PUBLIC=1` | Opt in to keenable.ai recovery |
| `CRAWL_BING_NEWS_SNIPPET=1` | Opt in to Bing news-snippet recovery |
| `CRAWL_FIRECRAWL_KEYLESS=1` | Opt in to keyless Firecrawl recovery |
| `CRAWL_BROWSER_NO_SANDBOX=1` | Sandbox escape for constrained containers |
| `CRAWL_NO_MARKDOWN=1` | Skip the markdown surface (it is output-only and ~25% of large-page CPU) |

Every variable, with defaults: the
[Environment table](references/technical-details.md#environment).

## Limits

- Logins, payments and CAPTCHAs are not bypassed.
- A wall that stays a wall ends as a typed error that says the render ran
  and found nothing.
- Render waits are bounded: pages that keep fetching in the background may
  be under-rendered even with `CRAWL_RENDER_WAIT=networkidle`.
- One machine: a single process with a worker pool. Multi-machine
  distribution is not built yet.
- The optional recovery lanes fetch on their own connections and do not
  re-apply the SSRF guard ([details](references/technical-details.md#limits)).

## Documentation

- [DESIGN.md](DESIGN.md): architecture, ports and adapters, worker model.
- [docs/assets/architecture.png](docs/assets/architecture.png): the pipeline
  on one page.
- [references/examples.md](references/examples.md): worked examples.
- [references/technical-details.md](references/technical-details.md): the JSON
  shape, every CLI flag, optional engines.
- [docs/benchmarks.md](docs/benchmarks.md): every figure per configuration.
- [docs/evidence.md](docs/evidence.md): the capability harness and its
  recorded runs, re-derivable offline.
- [docs/gallery.md](docs/gallery.md): one run across thirteen hard pages,
  failures included.
- [docs/monitor.md](docs/monitor.md): scheduled re-crawl and change digest.
- [docs/ROADMAP.md](docs/ROADMAP.md): what is coming, in what order.
- [CHANGELOG.md](CHANGELOG.md): release history.

## Contributing

`uv sync && make check`, then open a pull request:
[CONTRIBUTING.md](CONTRIBUTING.md). Security reports go through GitHub's
private vulnerability reporting: [SECURITY.md](SECURITY.md).

## License

[Apache-2.0](LICENSE). Dependencies keep their own licenses; the copyleft
details are in [ACKNOWLEDGMENTS.md](ACKNOWLEDGMENTS.md) and [NOTICE](NOTICE),
enforced by a licensing gate in CI.
