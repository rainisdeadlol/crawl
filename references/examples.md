# Examples

## One page to stdout

```bash
uv run crawl https://example.com
```

Expected: one JSON line with `status: "ok"` and a non-empty `fields["text"]`.

## Save and validate a batch

```bash
uv run crawl https://a.example https://b.example --workers 4 --worker-mode persistent > results.jsonl
python scripts/validate_results.py results.jsonl
```

The validator exits 0 only when every row has the required keys, no errors, and non-empty content.

## Bounded section from a seed

```bash
CRAWL_CACHE_DIR=/tmp/crawl-example-cache \
  uv run crawl https://example.com/docs --frontier 25 > docs.jsonl
python scripts/validate_results.py docs.jsonl
```

The frontier reads sitemap, RSS, and robots discovery from the seed origin. It stays same-origin and stops at 25 URLs.

## PDF extraction

```bash
uv run crawl https://example.com/report.pdf > report.jsonl
```

For an image-only PDF, require `tesseract` on PATH. OCR is capped at 10 pages at 200 dpi.

## Query-focused Python call

```python
import asyncio
from crawl import crawl
from crawl.schema import CrawlRequest

request = CrawlRequest(
    schema_version=1,
    url="https://example.com/docs",
    request_id="docs-refund-policy",
    query="refund policy",
    deadline_s=30.0,
)
result = asyncio.run(crawl(request))
print(result.status, result.fields["text"][:500])
```

`query` activates BM25 block focus. It changes ranking and link order, not the source content.

## Archive recovery

```bash
uv run crawl https://example.com/missing > result.jsonl      # Wayback by default
CRAWL_ARCHIVE_TODAY=1 uv run crawl https://example.com/missing > result.jsonl
CRAWL_CC_REPLAY=1 uv run crawl https://example.com/missing > result.jsonl
```

Enable one extra lane at a time. After each run, check
`fields["archive_source"]`, `fields["archived"]`, and
`fields["archive_timestamp"]`, and report archived results as archived.

## Local test fixture

```bash
uv run crawl http://127.0.0.1:8765/page --allow-local-fixture --cache-mode bypass
```

Use this only for a local test server: pointing it at a real target is a policy violation.
