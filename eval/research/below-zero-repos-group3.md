# Research: wxpath, crawler-buddy, teracrawl (extraction engineering value)

Date: 2026-10-20. /crawl baseline: Apache-2.0, trafilatura 2.4.0 core + trafilatura-rs + C accelerators,
curl_cffi transport, WCXB dev-set F1 0.9308 (60-page sample), ~340 URLs/s warm batch,
browser cold start 1.45s, cold CLI 316ms. E-commerce entity extraction is the known weak spot.

Selection method (GitHub search `q=crawler-buddy`, `q=teracrawl`, `q=wxpath`):

| Name | Search results (by stars) | Picked |
|---|---|---|
| crawler-buddy | `rumca-js/crawler-buddy` 259★ / `kopachlager/prerenderbuddy-*` 1-2★ (different product: plugins for a Prerender AI-visibility service) / others 0★ | `rumca-js/crawler-buddy` — unambiguous winner, only real crawler repo in the set |
| teracrawl | `BrowserCash/teracrawl` 294★ / `prasenjiterac/Teracrawler` 0★ (2020 stub, "URL and Data Types") | `BrowserCash/teracrawl` — unambiguous |
| wxpath | `rodricios/wxpath` 110★ (only result) | `rodricios/wxpath` — note: `wxpath/wxpath` does not exist; the library is not a wrapper, it is its own DSL engine |

Evidence method: raw.githubusercontent.com source reads (tokenizer/parser/engine/ops/etc. below the README),
GitHub REST API for repo metadata, issues, PRs, and licenses. `/crawl` is referenced at repo-relative paths
only; no local home paths, no real IPs in this report.

---

## 1. `rodricios/wxpath` (110★, Python, AGPL-3.0)

1. **What it actually does** (source): a declarative web-crawling DSL ("Web Query Language").
   One expression carries traversal *and* extraction, e.g.
   `url('https://quotes.toscrape.com')//span[@class='text']/text()`.
   Components, all source-read:
   - `src/wxpath/core/parser.py` — hand-written regex tokenizer (TOKEN_SPEC) + recursive-descent/Pratt
     parser producing an AST (`Segments`, `Binary`, `UrlCrawl`, `Xpath`, `Paginate`...). Supports
     `url()`, `///url()` (recursive crawl), `follow=`, `depth=`, `/map{...}` output construction,
     and `//wx:paginate(xpath, click=XPath, pages=N)` for browser pagination.
   - `src/wxpath/core/compiler.py` — `compile()` validates operators + syntax *without fetching*,
     producing an immutable `Plan` (steps, `requires_browser`, inline depth); `explain()` prints the
     plan as a SEED/EXTRACT/CLICK/PAGES table and picks backend HTTP vs Playwright.
   - `src/wxpath/core/ops.py` — operator dispatch via `@register` keyed on (func_name, args_types);
     operators yield `CrawlIntent` / `ProcessIntent` / `DataIntent`.
   - `src/wxpath/core/runtime/engine.py` — async intent pipeline, BFS/DFS crawl queue
     (`CrawlStrategy`), global `seen_urls`, `CrawlLimits`/`RunStats` (max_results, max_requests,
     max_pending, max_duration, max_response_bytes), hook chain (post_fetch/post_parse/post_extract),
     pagination plumbing to PlaywrightCrawler.
   - `src/wxpath/http/client/` — aiohttp-based crawler with RetryPolicy, RobotsTxtPolicy,
     AutoThrottler, sqlite/redis response caching, optional Playwright + playwright-stealth.
   CLI (`wxpath --explain ...`) and a Textual TUI exist.
2. **Strongest technical contribution**: the `compile()` / `explain()` split. Syntactic/operator
   validation and backend selection happen offline (no network, no evaluation of user functions
   during inspection — enforced in `compiler._syntax`), then a reusable Plan drives execution.
   This "validate cheaply, execute later" pattern is uncommon in scrape libraries.
3. **What it does better than /crawl**: a user-facing query language with an offline plan preview;
   browser pagination (`//wx:paginate`) driven by click XPath; hook chain; caching backends;
   result streaming with progress bars.
4. **What /crawl does better**: extraction quality (F1 0.9308 vs wxpath's naive XPath selections),
   raw speed (Rust/C accelerators, ~340 URLs/s vs pure-Python aiohttp), TLS fingerprinting
   (curl_cffi vs aiohttp), any content model for structured entities.
5. **Best reusable algorithm/implementation technique**: `compile()` in
   `src/wxpath/core/compiler.py` — shallow-parse for validation with a non-evaluating syntax parser
   (`SyntaxParser.parse(WXPathParser(), expression)`), then `Plan` as frozen dataclass with a
   deepcopied segments tree for re-use. Also the `@register` operator table in
   `src/wxpath/core/ops.py` (keyed by `(name, arg-type-tuple)`, explicit errors on unknown ops).
6. **Weakest architectural decision**: engine-level depth control. Depth/max_depth resolution lives
   in `WXPathEngine._execute` rather than the operators, and the code comments admit it
   ("In the future, the operation handlers (ops.py) could be responsible"). Consequence: inline
   `depth=` is only honored for the *initial* URL and `url(//xpath, depth=N)` relative-depth is
   unsupported. Secondary: `wxpath_async_blocking_iter` spins up a fresh event loop per iterator.
7. **Notable PRs/issues**: 0 open issues. Merged PRs #31-36 (worker release on cancel, limits + run
   stats, query helpers, error surfacing, charset honoring); open PR #28 ("Headless browser").
8. **Performance claims reproducible?**: The README shows a tqdm trace (~72 it/s). No benchmark
   suite in the repo, so it cannot be reproduced as written. I installed the published package
   (pip) and ran the README example against quotes.toscrape.com: 10 results in 0.94s wall-clock
   including fetch — consistent with "a few hundred ms per page, Python-bound" but not a
   controlled benchmark. Verdict: claims are vague and not benchmark-reproducible.
9. **License**: AGPL-3.0 (verified against LICENSE file). Conflicts with /crawl's Apache-2.0 if any
   code were shared; ports would require reimplementation, not copy.
10. **Verdict: EXPERIMENT.** The compile/explain Plan pattern is worth stealing as an idea (cheap
    offline validation + backend selection), but the AGPL-3.0 license blocks direct reuse and the
    repo's core product (an XPath DSL) overlaps /crawl's job by at most 10%; run a spike to decide
    whether an offline "explain" view for extraction recipes pays for itself.

---

## 2. `rumca-js/crawler-buddy` (259★, Python/Flask, GPL-3.0)

1. **What it actually does** (source): a Flask HTTP crawling *server* that returns standardized
   JSON metadata for any URL — title, description, thumbnail, language, date_published, feed_url,
   plus Response/Headers/Entries sections. Not a content extractor. Actual mechanisms read:
   - `src/crawler.py` — `Crawler.get_crawl_with_method()`: cache hit → wait-for-response → enqueue.
     `CrawlerTypeGet` / `CrawlerTypeSocialData` dispatch. "This is crawler software, not a scraper"
     (README, honest).
   - `src/crawlercontainer.py` — in-memory crawl history/cache: TTL expiry (`time_cache_m`, default
     10 min), `records_size` cap (default 500), dedup of identical requests, `wait_for_response`
     polling with `time.sleep(10)`.
   - `src/entryrules.py` + `entry_rules.json` — per-URL *backend selection by regex*: YouTube →
     RequestsCrawler, reddit JSON/RSS → HttpMorphCrawler, media domains (NYT, WSJ, X/Twitter...) →
     SeleniumChromeFull, x.com/politico → CurlCffiCrawler, raw.githubusercontent → RequestsCrawler.
   - `src/webtools/crawlers/` — 11+ backend implementations behind a shared `CrawlerInterface`:
     curl_cffi (`curlcffi.py`, impersonate="chrome"), httpx, stealth-requests, httpmorph, httpcloak,
     selenium variants, playwright, scrapy, botasaurus, yt-dlp, crawlee.
   - Root-level `crawler*.py` scripts — one runnable demo per backend; `crawlcache.py` is the Flask
     server entry (cached-crawl front end).
2. **Strongest technical contribution**: per-URL backend selection by domain rules
   (`entryrules.json` → `EntryRules.get_browser(url)`), so a URL can be routed to a cheap
   curl_cffi fetch or a full browser depending on known-hostile sites. Second: the honest
   multi-backend CrawlerInterface contract with per-request crawler_name + handler override.
3. **What it does better than /crawl**: the entry-rules routing idea; RSS/atom/OPML ingestion and
   feed autodiscovery; social metadata (YouTube via yt-dlp, Reddit, HN, GitHub); standardized
   metadata output schema; an HTML status/history UI.
4. **What /crawl does better**: everything extraction: content F1 0.9308 vs bare title/description
   scraping; ~340 URLs/s vs single-fetch ~0.8-1.3s; no UI/server footprint; no GPL constraint.
5. **Best reusable algorithm/implementation technique**: `src/entryrules.py`
   `EntryRules.get_browser(url)` — a tiny, effective domain→backend router that could be lifted
   almost verbatim to pick transport (curl_cffi vs Playwright) per domain in /crawl's JS path.
   `src/crawlercontainer.py`'s TTL + dedup + wait-for-response cache is also a compact pattern,
   though /crawl already has pooling/caching.
6. **Weakest architectural decision**: no tests at all (issues #402/#395 *ask the maintainer to add
   unit tests*), and the code is split across 15+ top-level `crawler*.py` demo scripts + `src/` +
   an external `webtoolkit` package from the same author. `src/webtools/crawlers/crawlerpool.py`
   is broken Python (duplicate `def get`, class-level `pool = None`, `get` without self). 97 open
   issues, effectively unmaintained quality gate.
7. **Notable PRs/issues**: open #119 (auto-tick Cloudflare Turnstile via 2captcha solvers — links a
   2captcha example), #402 + #395 (begging for unit tests), #388 (Last-Updated semantics), #407
   (playwright crawler cleanup). No merged PRs of note found in the recent window.
8. **Performance claims reproducible?**: README speed table — Requests 1.28s, CurlCffi 0.83s,
   Stealth 0.79s, Httpx 5.19s, crawlee 14.4s (single URL, no harness, no dataset). Not
   reproducible: no benchmark script in the repo, one-off manual numbers. I did not run the server
   (requires Docker + `webtoolkit` environment); source-only review.
9. **License**: GPL-3.0 (verified). Incompatible with /crawl's Apache-2.0 for any shared code.
10. **Verdict: REJECT.** 97 open issues, zero tests, broken pool module, GPL-3.0, and its entire
    value proposition (URL metadata server) does not overlap /crawl's extraction engine; the one
    good idea (entry-rules backend routing) is ~30 lines /crawl can add itself.

---

## 3. `BrowserCash/teracrawl` (294★, TypeScript, MIT)

1. **What it actually does** (source): a thin (~900 lines TS total) Fastify HTTP API that wraps three
   external services: Browser.cash remote browsers (paid, `BROWSER_API_KEY` required),
   browser-serp (Google SERP), Datalab Marker (PDF→markdown). Routes read from `src/`:
   - `src/crawl.ts` — `POST /crawl` (SERP top-N → scrape), `POST /scrape` (single URL → markdown).
   - `src/serp.ts` — SERP proxy to an upstream search service.
   - `src/pool.ts` — session pool (`@browsercash/pool` from a **git** dependency,
     Mega-Tera/browser-pool), max 50 uses / 5 min per session, health checks.
   - `src/scraper.ts` — the actual technique: `scrapeUrlWithFallback` runs `scrapeUrlFast`
     (reuse existing context, block image/font/media/stylesheet via route interception, wait only
     `domcontentloaded`, timeout 10s) and falls back to `scrapeUrlSlow` (fresh context, `waitUntil:
     load`, 20s timeout, `waitForFunction` on body text length) if fast returns < 200 chars.
     `extractContentAndTitle` does a single in-page `page.evaluate`: picks the first semantic
     selector (`main`, `article`, `[role="main"]`, `#content`...) with >200 chars, clones it,
     strips script/style/iframe/svg, else clones body and also strips header/footer/nav/aside.
   - `src/markdown.ts` — sanitizing HTML→Markdown pipeline (strip on* handlers, javascript: URIs,
     base64 images→alt placeholder, collapse whitespace) over node-html-markdown.
   - `src/perf.ts` — color-coded request/step timing logger.
   So it is a "crawler API" whose only real engineering is browser-side fast/slow scraping and
   markdown conversion; all fetching/rendering/anti-bot work is Browser.cash's.
2. **Strongest technical contribution**: the two-phase scrape (`scrapeUrlWithFallback`) with an
   in-page main-content detector and a content-length gate, plus semantic-selector-first extraction
   in a single evaluate round trip. The `configuredContexts` WeakSet in `ensureRouteBlocking`
   (configure route blocking once per context, not per page) is a small but correct perf detail.
3. **What it does better than /crawl**: JavaScript/SPA pages render correctly via real Chrome;
   anti-bot protection is Browser.cash's problem; PDF→markdown conversion (Marker) is built in;
   in-browser main-content detection avoids dead-page heuristics.
4. **What /crawl does better**: throughput (no browser on the hot path; ~340 URLs/s vs one page per
   browser navigation), cost (no paid API dependency), determinism, structured extraction quality
   (F1 0.9308 vs plain markdown), licensing simplicity is a wash (MIT vs Apache-2.0, both fine).
5. **Best reusable algorithm/implementation technique**: `scrapeUrlWithFallback` +
   `extractContentAndTitle` in `src/scraper.ts` — the fast/slow escalation ladder with an explicit
   success gate (CRAWL_MIN_CONTENT_LENGTH) is the right shape for /crawl's JS path: try cheap
   domcontentloaded extraction first, escalate to full-load with render wait only when the cheap
   path yields thin content. The route-abort of heavy resources on the fast path is the enabler.
6. **Weakest architectural decision**: the product is a paid-service advertisement — the repo cannot
   run without a Browser.cash key, PDF support needs a second paid key (Datalab), and
   `@browsercash/pool` is pinned to a git URL, not a registry version. There is almost no
   standalone reusable surface; ~900 lines total.
7. **Notable PRs/issues**: open PR #2 (lazy pool init + `POST /drain` endpoint for session cleanup);
   open issue #1 (use SearXNG instead of browser-serp). Nothing else — 2 open issues total, repo
   last pushed 2025-12-03 (dormant ~10 months as of today).
8. **Performance claims reproducible?**: README claims "#1 coverage (84.2%)" on the scrape-evals
   benchmark across 14 providers. NOT reproducible: (a) the cited scrape-evals PR #13 link returns
   404 (the benchmark repo has moved to martynasoxylabs/scrape-evals, 3★); (b) I searched that
   benchmark repo for "teracrawl" — zero results, so teracrawl is not in any of its results files;
   (c) the README contradicts itself (84.2% in text vs 82.1% in the image alt text); (d) reproducing
   it needs paid Browser.cash + Datalab keys. I did not run the server (no API keys available).
9. **License**: MIT (verified).
10. **Verdict: REJECT.** Dormant repo (last push 2025-12), unverifiable #1-coverage claim
    (dead link, absent from the benchmark, self-contradictory numbers), every useful piece is a
    paid-service dependency, and the one portable idea (fast/slow scrape escalation with a
    content gate) is ~40 lines /crawl should reimplement without adopting the repo.

---

## Summary table

| Repo | Stars | License | Best idea worth stealing | Blockers | Verdict |
|---|---|---|---|---|---|
| `rodricios/wxpath` | 110 | AGPL-3.0 | `compile()`/`explain()` offline plan validation (`compiler.py`); `@register` operator table (`ops.py`) | AGPL vs Apache-2.0; no benchmarks; engine-level depth control is fragile | EXPERIMENT |
| `rumca-js/crawler-buddy` | 259 | GPL-3.0 | domain→backend routing via `entry_rules.json` (`entryrules.py`) | 97 open issues, zero tests, broken `crawlerpool.py`, no content extraction | REJECT |
| `BrowserCash/teracrawl` | 294 | MIT | fast/slow scrape escalation with content-length gate (`scraper.ts`) | dormant, paid-service stack, claim #1-coverage unverifiable (dead link, absent from benchmark, 84.2 vs 82.1 inconsistency) | REJECT |

All three are below the line for /crawl: none competes on extraction quality, none has a benchmark
harness that survives inspection, and two of three licenses (AGPL/GPL) are incompatible with
Apache-2.0 code sharing. The only genuinely reusable artifacts are patterns, not code:
1. offline plan validation + backend selection (wxpath, ~200 lines to reimplement),
2. domain→backend routing (crawler-buddy, ~30 lines),
3. fast/slow scrape escalation with a thin-content gate (teracrawl, ~40 lines).
