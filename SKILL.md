---
name: crawl
description: Use crawl CLI for bounded web pages, sections, and PDFs.
---

# Crawl Skill

`crawl` fetches URLs and returns structured text, links, images, tables, and metadata. It handles single pages, small URL lists, sitemap-seeded sections, PDFs, and public-archive recovery. It does not click, log in, or traverse a site to arbitrary depth.

## Objective

Produce a reviewed extraction result for every requested URL, with clean text and structured fields, typed errors, and source labels for archived content.

## When to use

- Extract clean text and structured fields from one URL or a small URL list.
- Crawl a bounded section from a seed sitemap, feed, or robots file.
- Extract a PDF, including an image-only PDF that needs OCR.
- Recover a missing page from Wayback, archive.today, or Common Crawl.
- Mine SPA route data from Next, Nuxt, Astro, or Remix pages before paying for a browser render.

## When NOT to use

- Interactive browser tasks that need clicks, logins, or multi-step navigation.
- Large multi-domain crawls that need a scheduler and rate policy.
- Arbitrary-depth site traversal. The frontier is single-level by default (`--frontier N --depth D` opts into D more rounds, still capped at N URLs).
- Bypassing access controls. Check site terms before a site-wide sweep. The frontier respects `robots.txt` by default.

## Prerequisites

Installed CLI: `crawl URL` works as-is (install with
`uv tool install git+https://github.com/rainisdeadlol/crawl`).

For the repository checkout you also need `uv`. Chromium is needed for
JavaScript-shell pages.

```bash
cd /path/to/crawl
uv sync
uv run patchright install chromium
```

Dependencies are locked in `uv.lock`. No API key is required. Optional self-hosted services use the environment variables in [technical-details.md](references/technical-details.md).

Initial state checks:

- `uv run crawl --help` exits 0.
- `make check` passes before you change code.
- The target URLs are public or you own them.

## Workflow

### 1. Inspect

Identify the input type and the wanted output:

- One URL, a URL list, a PDF URL, or a seed URL for a section.
- Whether text, markdown, tables, links, or archive provenance matter.
- Whether the site permits the requested crawl.

Do not fetch private or local addresses for a real task. `allow_local_fixture=True` is for tests only.

### 2. Plan

Choose the smallest bounded call:

- One URL: `crawl`.
- Several URLs: `crawl_many`, with `worker_mode="persistent"` unless isolation is required.
- Seed section: `crawl_frontier` with a hard URL cap.
- Query-specific extraction: set `CrawlRequest.query` for BM25 block focus.
- Missing page: use the default Wayback lane first. Enable one extra archive lane at a time.

### 3. Execute

One page:

```bash
uv run crawl https://example.com
```

URL list:

```bash
uv run crawl https://a.example https://b.example --workers 4 --worker-mode persistent
```

Bounded section:

```bash
uv run crawl https://example.com --frontier 50
```

Python API:

```python
import asyncio
from crawl import crawl, crawl_many, crawl_frontier
from crawl.schema import CrawlRequest

req = CrawlRequest(schema_version=1, url="https://example.com", request_id="r1")
result = asyncio.run(crawl(req))
```

Batch and frontier calls require a `if __name__ == "__main__":` guard, because Python 3.14 forks workers with `forkserver`.

Save stdout to a JSONL file when the result must be reviewed or passed downstream:

```bash
uv run crawl https://example.com > results.jsonl
```

### 4. Verify

Validate the output:

```bash
python scripts/validate_results.py results.jsonl
```

The validator exits 0 only when every row has the required keys, `status: "ok"`, no errors, and non-empty extracted content. Review `errors` for any failed row before retrying.

Check archive results for `fields["archive_source"]` and `fields["archived"]`. An archived result must never be reported as live.

### 5. Report

Report the number of requested URLs, the number of successful results, any failed URLs with their errors, and any archive sources used. Include the output path when a JSONL file was written. Do not claim success for a row you did not inspect.

## Decision rules

IF one URL is requested:
  Use `uv run crawl URL`.
ELSE IF a short URL list is requested:
  Use `uv run crawl URL1 URL2 --workers 4 --worker-mode persistent`.
ELSE IF the user asks for everything under a section:
  Use `uv run crawl SEED --frontier N` with an explicit N.

IF the target is a PDF:
  Use the same CLI. Require `tesseract` for image-only PDFs.
ELSE IF the static HTML is short and has an inline script:
  Allow one bounded browser render.

IF an archive result is used:
  Label it with its source and timestamp.
ELSE:
  Label it live.

IF a target needs login, payment, or CAPTCHA bypass:
  Stop and report the blocker. Do not add a paid service.
ELSE IF the target needs a local or private address:
  Use `allow_local_fixture=True` only for a local test.

## Error handling

- `CrawlRequest` validation failure: check `schema_version`, `request_id`, `deadline_s`, and the URL scheme.
- Local-address refusal: remove `allow_local_fixture` for real targets.
- `status: "error"` with HTTP text: read `errors` and check the URL. The CLI already made one fresh attempt; use `--no-retry` to inspect the first attempt alone.
- Empty text from an HTTP 200: treat as a typed extraction error, not success.
- Browser or worker timeout: reduce the URL cap or deadline, then rerun. Do not increase the deadline past the configured ceiling.
- Missing archive result: enable one extra archive lane at a time. Stop after two failed lanes.
- `make check` failure: fix the reported test, lint, or contract before shipping.
- Stop when a task needs authentication bypass, a paid solver, arbitrary-depth crawling, or destructive action on the target.

## Safety constraints

- Respect site terms and `robots.txt` for site sweeps. `respect_robots=False` is an explicit opt-out, not a default.
- Never use `allow_local_fixture` against a real target.
- Never put credentials or API keys in a shell command or a committed file.
- No paid proxies or paid CAPTCHA solvers.
- Do not overwrite an existing results file without asking.
- Hidden state is a defect. Keep result construction in `schema.py` and `pipeline.py`.
- Validation gates must stay non-vacuous. Do not weaken a test to make a run green.

## Completion criteria

- Every requested URL has one result row.
- `scripts/validate_results.py` exits 0 for the saved output.
- Every `error` is reviewed and reported.
- Archive results carry source and timestamp and are not reported as live.
- `make check` passes when the task changed code.
- The final report names successful URLs, failed URLs, and the output path.

## References

- [references/technical-details.md](references/technical-details.md)
- [references/examples.md](references/examples.md)
- [scripts/validate_results.py](scripts/validate_results.py)
