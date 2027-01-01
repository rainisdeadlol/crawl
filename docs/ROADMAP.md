# Roadmap

No dates. Items move when the evidence is there. Open an issue to discuss an
idea; this file states the order.

## Now

- MCP server over the Python API: capability-gated tools, smallest output by
  default, typed errors. Agents are a primary audience and cannot reach crawl
  through MCP yet.
- Machine-readable error codes on CLI error rows, so agents can branch
  without parsing prose.
- Token-budgeted output: rank blocks by relevance to a query, pack to a hard
  token budget, report tokens used and saved.
- Every extracted fact carries a locator into the fetched bytes: body hash,
  byte offsets, source section. Verifiable offline.

## Next

- Deterministic schema-first extraction: JSON Schema in, validated JSON out,
  cheapest strategy first (JSON-LD, microdata, oEmbed, first-party JSON, CSS,
  render), no model in the loop.
- URL-vs-URL structured diff with per-field citations.
- Local corpus search over the cache index: ask what you already crawled,
  never re-crawl to answer.
- SQLite/Parquet export with the source URL on every row.
- Selector self-healing: when extraction returns too little, a repair pass
  retries structurally and records what it changed. Failed repair is
  `partial`, never a silent empty success.

## Later

- Deep, resumable frontier with depth, priority, and per-host budgets.
- Time-travel queries over free archives: `--as-of`, snapshot history,
  cross-date field diffs.
- Visual and structural change detection beside the text diff.
- Cross-source field reconciliation with conflict reports.
- SQL over a crawled corpus with citations on every answer.
- Adapter/plugin API: site-specific parsers loadable from outside the core.

## Out of scope

Paid proxies and CAPTCHA solving, authenticated crawling, built-in LLM
summarization, and vision-model features. It is free and local, and it
reports what a fetch can and cannot prove; reasoning is left to your own
model.
