# Design

## Shape

One public entry point, one funnel, one state owner, ports and adapters.

```text
crawl.api.crawl / crawl_many / crawl_frontier   public async entry points
  -> crawl.pipeline.run        the main funnel; error rows come from schema.error_result
       uses ports               FetchPort, ExtractPort, CachePort, DiscoveryPort
       owns state               CrawlContext, created fresh per request
       owns resources           ResourceScope, cleaned up on every exit path
```

Adapters implement the ports. The pipeline depends on the ports for the
generic paths; known-site lanes dispatch by name to their own adapters.
`import-linter` enforces the direction: no adapter may import the pipeline,
and no side engine may bypass the port layer.

## Layering

```text
api > pipeline > resources > adapters > ports > _internal > state > events > schema > net > config
```

Higher layers may import lower layers, never the reverse. Adapters implement ports.

## Batch

`crawl_many` runs each URL in a worker process through `pebble.ProcessPool`, with a per-task deadline and a recycle ceiling. `worker_mode="fresh"` retires a worker after every URL; `"persistent"` reuses it up to the ceiling. Both modes traverse the same code path. An equivalence test compares repeated runs and fresh-versus-persistent workers, including a seeded leak. A crashed or timed-out worker becomes an error result for that URL; the rest survive.

## Frontier

`crawl_frontier(seed, max_urls=N, retry_on_error=False)` discovers URLs from the seed through the discovery adapter (sitemap, RSS, robots), same-origin guarded and bounded, then crawls them with `crawl_many`. If the seed yields no discovery data, the seed itself is crawled. `depth` (default 0) adds link-following rounds from crawled pages, still same-origin, robots-gated and capped at `max_urls`; at depth 0 the frontier is single-level and does not re-discover from each crawled page. Enable `retry_on_error` for the same second attempt the CLI uses.

## Retry pass

`CrawlRequest.retry_on_error` defaults to true, so `crawl()` makes a second
attempt on an error or an empty-text result, with a new `CrawlContext` and
`ResourceScope`. The result records `fields.attempts`. Pass
`retry_on_error=False` for a single attempt. The CLI enables retry unless
`--no-retry` is passed; `crawl_frontier()` exposes the same flag.

## Content routing and cache

The pipeline dispatches on fetched bytes. A PDF goes to the two-engine PDF port with a tesseract OCR fallback for image-only pages; other bytes go to the HTML extractor. An anti-bot interstitial can use a self-hosted FlareSolverr last resort. A JavaScript-shell page (short static text plus inline script) gets one bounded browser render; if the render yields more text it wins, otherwise the static result stands. Static pages never launch a browser.

The cache honors `cache_mode`: `bypass`, `read_write`, `hit_only`, `miss_only`. A replay is verified for schema, expiry, and content hash before use.

## Invariants

- **No hidden state.** Per-request state lives in `CrawlContext` and is released on exit. Runtime modules have no module-level mutable state.
- **Deterministic modes.** Cold and warm runs share one code path. Equivalence tests prove repeated runs and both worker modes produce identical output.
- **Clean exits.** `ResourceScope` and the browser launcher kill process groups on success, failure, cancel, and timeout.
- **Shared pacing.** Retries spend tokens from the same per-host `aiolimiter` token as the first attempt, so a retry wave cannot re-burst a rate-limited host.
- **Comparable measurements.** The benchmark scorer rejects rows without commit, load, egress, and fixture hash.

## Rules

- One funnel: `CrawlResult` is constructed only in `schema.py` and `pipeline.py`.
- No module-level mutable state in runtime modules.
- Tests use local fixtures; no external network.
- A gate must be non-vacuous: it has a seeded-failure test proving it bites.
- Test order is randomized (`pytest-randomly`) and coverage has a floor, so an order-dependent or unmeasured path cannot quietly pass.
