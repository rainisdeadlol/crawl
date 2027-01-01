# Below-Zero Repos Group 2: Repository Intelligence Report

**Target:** /crawl (trafilatura 2.4.0 core + trafilatura-rs + C accelerators, curl_cffi transport,
WCXB dev-set F1 0.9308 on 60-page sample, ~340 URLs/s batch warm, e-commerce entity extraction
basic, browser cold start 1.45s, cold CLI 316ms)
**Repos researched:** WCXB (benchmark), awesome-scraping (curated list), AnyCrawl (Node crawler)
**Date:** 2026-12-26
**Method:** GitHub API + raw.githubusercontent.com source reads. No code files in /crawl were
modified. Scratch clone used for WCXB verification, discarded after.

---

## Quick verdicts

| Repo | Type | Verdict | One-line reason |
|---|---|---|---|
| WCXB | benchmark + GT corpus | **ADOPT** | It is the only open multi-type (article/product/forum/collection/listing/docs/service) extraction benchmark and /crawl's 0.9308 was computed with its own scorer, so it should become /crawl's canonical regression suite with the split contamination (139 pages, issue #3) filtered out |
| awesome-scraping | curated list | **EXPERIMENT** | No license file (read-only reference), but mining it produced 5 genuinely-new candidates: price-parser, extruct, chompjs, selectolax, html5-parser |
| AnyCrawl | Node SaaS crawler | **REIMPLEMENT** (small parts) | Port only `smartWait` (per-domain DOM-stability timing cache, attacks browser cold start 1.45s) and `Cache` (two-part hash + max_age semantics); the codebase itself is an unportable hosted-SaaS monorepo |

Note on /crawl's own dependency claim: `scrapling` and `httpx` are NOT actual dependencies of
/crawl (grep of pyproject.toml/uv.lock and source). They appear only as competitor-simulation
labels inside `crawl/_internal/classifier.py`. `pymupdf` is only transitive via `pdf-inspector`.
Real stack: trafilatura, lxml, python-lolhtml, curl_cffi, cssselect, orjson, diskcache, pypdfium2,
pdfplumber, pdf-inspector, zstandard, pebble, aiolimiter, trafilatura-rs, optional patchright.

---

## 1. WCXB (Murrough-Foley/web-content-extraction-benchmark)

**Repo state:** 15 commits; last commit `c039d5e` 2026-04-04 (v1.0). Dormant 8+ months. Site:
webcontentextraction.org. Paper: arXiv 2605.21097. Zenodo DOI 10.5281/zenodo.19316874.

### (1) What it actually does (from source)

- **Corpus on disk (verified by ls):** `dev/` = 1,497 pages, `test/` = 511 pages, 2,008 total,
  1,613 domains, 7 page types with matched dev/test distributions: article 793, service 165,
  product 119, collection 117, forum 113, listing 99, documentation 91.
- **Directory layout:** `dev/html/NNNN.html.gz` (gzipped raw HTML) + `dev/ground-truth/NNNN.json`
  (ground truth), `metadata.json`, `evaluate.py` (the scorer), `test/results/`
  (shipped rs-trafilatura submission).
- **Ground truth schema** (`dev/ground-truth/0001.json`): `{schema_version, url, file_id,
  _internal:{page_type:{primary, confidence,...}}, ground_truth:{title, author, publish_date,
  main_content, with[], without[]}}` where `with`/`without` are snippets that must/must-not
  appear in extracted output.
- **`evaluate.py` (verified by reading and executing):**
  - `word_f1(pred, ref)`: `re.findall(r'\w+', ...lower())` tokenization, multiset overlap via
    `Counter` intersection, P = overlap/len(pred), R = overlap/len(ref), F1 = harmonic mean.
    Edge cases: empty ref with empty pred returns (1,1,1); empty pred with non-empty ref returns
    (0,0,0). Missing predictions score 0.
  - `snippet_check(text, snippets)`: case-insensitive substring containment, returns
    match_count/len(snippets); empty snippet list returns 1.0.
  - `evaluate_results()`: **macro-averages** per-page P/R/F1 over pages (each page weighted
    equally regardless of length).
  - CLI: `python evaluate.py --split dev|test --results preds.json [--per-type]`. Per-type
    breakdown keys include `category` which maps to `collection`.
  - `title`, `author`, `publish_date` are loaded into gt_data but **not scored** — only
    main_content F1 + with/without snippet rates are scored.

### (2) Strongest technical contribution

The page-type taxonomy. It is the first benchmark that measures extraction across structural
page categories (product grids, forum threads, docs with code blocks) rather than articles
only. The paper's headline: top systems converge on articles (F1 = 0.93) but diverge on
structured types (F1 = 0.41-0.84). This directly matches /crawl's known weak spot (e-commerce
product entities).

### (3) What it does better than /crawl

- It is ground truth, not an extractor; its value to /crawl is the 119 dev + 28 test product
  pages, 117 collection pages and 113 forum pages that no other open benchmark provides.
- Product-type scoring with `with`/`without` snippet checks (e.g. price/currency spans must
  be present, nav text must be absent) is a stricter eval for product-entity extraction than
  /crawl's current fixture set.

### (4) What /crawl does better

- /crawl is an extraction engine with a measured F1 (0.9308 on the 60-page dev sample,
  computed with WCXB's own `evaluate.py` functions, see
  `bench/arsenal_c_ecosystem.py` lines 165-220 which imports `load_ground_truth`,
  `snippet_check`, `word_f1` from the WCXB repo). WCXB itself does not produce extraction
  output at all.
- /crawl's single-URL latency (36.9ms trafilatura, 21.0ms rs-traf) is measured; WCXB's only
  shipped result file has 5 pages with claimed 0.115s total.

### (5) Best reusable technique (concrete)

- `evaluate.py::word_f1` (multiset Counter overlap, macro-average per page) and
  `snippet_check` (with/without positive/negative evidence) — /crawl already imports both
  directly in `bench/arsenal_c_ecosystem.py`. Recommendation: vendor the two functions into
  `tests/eval_scoring.py` (MIT? see license caveat below) so the dev regressions are stable
  without the full clone.
- The `with`/`without` snippet mechanism is the reusable part for /crawl's product-entity
  evals: assert extracted text contains "€24.90" and not "Add to cart".

### (6) Weakest architectural decision

The test split is not held out. **Issue #3 (open, 27.2% contamination):** 139 file_ids (27.2%
of the 511 test pages) also exist in dev; all 139 are byte-identical HTML; 106/139 share the
same main_content. The `metadata.json` `files` map is keyed by bare file_id and silently drops
dev copies of duplicates (holds 1,869 of 2,008 entries; per-split counts disagree with the
`splits` header). Any system tuned on dev and then "verified" on test is partially
self-evaluated. Also issue #2 (open): 7 pages have ground-truth main_content not present in
the shipped HTML (browser-rendered GT vs curl-scraped HTML; e.g. 4145 body = 0 chars but GT
6,599 chars).

### (7) Notable PRs/issues (with numbers)

- #3 (open) — 139 pages in both dev and test. Critical for any test-set claim.
- #2 (open) — 7 pages GT not in HTML (4145, 4147, 4314, 4607, 4838, 4278 and one more).
- #5 (open) — FolioSift 0.4.0 submission, claims test F1 0.8860 using the unmodified evaluator;
  **trains layout classifiers on 1,310 of the 1,497 dev pages**, filtered against the test
  metadata and hashes (the author's own disclosure). Shows the intended methodology for
  reusing dev data legitimately.
- #4 (open) — htmlsift results PR (another trained-system submission).
- #1 (closed) — "Withdrawn".
- No commits since 2026-04-04: **no benchmark methodology changes or new splits exist to
  adopt**. The arXiv paper (v1) matches the current repo.

### (8) Reproducibility of performance claims

**Not reproducible, and I verified this by running the repo's own code:**

- The README/paper claim rs-trafilatura = 0.893 on the test set, but the shipped
  `test/results/rs-trafilatura_results.json` contains **only 5 of 511 predictions**
  (`total_files: 5`). Running `python evaluate.py --split test --results <converted>` over
  those 5 pages scores the other 506 as zeros.
- Even on those 5 pages the shipped metrics do not round-trip: the file's own headline says
  P=0.9303, R=0.9543, F1=0.9379, but re-running the repo's `word_f1`/macro logic over its own
  payloads gives P=0.9625, R=0.9491, F1=0.9523. An independent multiset implementation
  confirmed my recompute, so the shipped aggregate metrics were produced by a different
  (older or modified) scoring run than the payloads in the file.
- Conclusion: do not cite WCXB's published baselines as verified numbers; recompute them.
  /crawl's own 0.9308 on the 60-page dev sample is computed from first principles via
  `bench/arsenal_c_ecosystem.py` and is the more trustworthy number.

### (9) License

**CC-BY-4.0** for the dataset (paper: CC-BY-4.0). Attribution required for redistribution.
`evaluate.py` is in the same repo; treat it as CC-BY-4.0 (attribution required, no copyleft
on derived code). Do not embed copies verbatim in /crawl without the attribution header.

### (10) Verdict

**ADOPT** — it is the only benchmark that covers the page types where /crawl is weakest
(product 119 dev + 28 test pages), and /crawl's fidelity number was already computed with its
scorer. Adopt as canonical regression suite, with two conditions: (a) filter the 139
dev/test-overlap pages (issue #3) and the 7 GT-missing pages (issue #2) from any test claim,
and (b) never cite its shipped baseline numbers without recomputing them, since the shipped
results file does not reproduce (5/511 pages, inconsistent aggregate metrics).

---

## 2. awesome-scraping (ScrapeRouter/awesome-scraping)

**Repo state:** created 2026-01-20, actively maintained (pushed 2026-12-26), ~19 stars,
**no LICENSE file** (GitHub API license: None — treat as read-only reference, do not
redistribute content).

### (1) What it actually does (from source)

- A curated catalog of ~400 scraping libraries/tools across 28 categories
  (`categories.json` schema: key, display_name, description, best_for, examples), plus a
  "Hall of Fame" and "Artefacts" section for old/unmaintained tools.
- **Daily automated maintenance:** `.github/workflows/update-readme.yml` runs cron
  `0 0 * * *` (00:00 UTC daily), invokes `scripts/update_readme.py` which uses
  `utils/github.py` to hit the GitHub API for stars/last-commit dates and regenerate
  `README.md` and `history/YYYY-MM-DD.md` snapshots. Auto-commits with a GitHub token.
- **LLM categorization:** `categorize.py` (OpenRouter + `google/gemini-2.0-flash` via
  `CATEGORIZE_USING_LLM` env) one-time assigns categories to new submissions. GitHub
  issues are the submission mechanism.

### (2) Strongest technical contribution

None of extraction engineering. It is curation automation: the daily-cron + history-snapshot
pattern (a machine-maintained dependency radar) is the only transferable technique.

### (3) What it does better than /crawl

Nothing. It produces no extraction code and no benchmarks; it is a discovery index.

### (4) What /crawl does better

Everything technical; /crawl is the kind of repo this list catalogs.

### (5) Best reusable technique

None in /crawl's scope. (The update-readme cron + `history/` snapshots could be borrowed for
/crawl's `bench/results/` but /crawl already commits per-run JSONLs.)

### (6) Weakest architectural decision

No license file (legal ambiguity for any reuse of the list itself); categories are
LLM-assigned so entries can drift between categories between runs; entries are one-line
descriptions with no quality signal beyond stars.

### (7) Notable PRs/issues (with numbers)

- PR #1 (merged 2026-04-21) — harden update-readme with circuit breakers.
- Issue #1 (open) — lowercase Chromium variants break the `suite-OS-selector` OS mapping in
  the docs.
- The automated daily commits themselves are the notable "PRs" (hundreds of version bumps).

### (8) Reproducibility of performance claims

No performance claims to check. The only verifiable property (daily update cadence, star
counts) was confirmed by reading the workflow YAML.

### (9) License

**None** (no LICENSE file). Do not copy list content into /crawl docs without licensing it
first.

### (10) Verdict

**EXPERIMENT** — the repo itself has no license and no code to port, but mining its catalog
against /crawl's actual stack produced five genuinely-new, license-clean candidates worth
bench-running (detailed below). The list is a discovery radar, not a dependency.

### Mining: new candidates (NOT already used by /crawl)

Already used / already covered and skipped: trafilatura, curl_cffi, lxml, cssselect,
patchright (Playwright fork), pdfplumber, pypdfium2, pdf-inspector (+transitive pymupdf,
courlan, htmldate), firecrawl/crawl4ai (SaaS markdown; not a fit), selenium/playwright base
(covered by patchright), boilerpy3/readability/extractous-family (already benchmarked in
`bench/arsenal.md`), advertools, furl, dateparser, xmltodict, feedparser (RSS only), tldextract
(domain TLD handling; minor), js-xss (JS-only), bleach (sanitizer, not extractor), geoipstore,
smartclaude, supacsv.

Five candidates that /crawl has not evaluated, all directly relevant to its known weaknesses:

| Candidate | License | Relevance to /crawl | Action |
|---|---|---|---|
| **price-parser** (scrapinghub/price-parser) | BSD-3-Clause | **E-commerce weakness.** `Price.fromstring(s, currency_hint, decimal_separator, digit_group_separator)` returns `amount` as `Decimal` + `currency` symbol parsed from raw text, with locale-aware separator guessing and a bundled `_currencies.py` table (~36KB). Drop-in for product price/sale/currency entities. | **Benchmark first** — run on WCXB product pages (119 dev) vs current /crawl output |
| **extruct** (scrapinghub/extruct) | MIT | Structured-data extraction: JSON-LD, Microdata, RDFa, OpenGraph via a single `extruct.extract(url, html)` returning a dict of named extractors. Complements /crawl's basic `json_ld` field. | Benchmark |
| **chompjs** (Nykakin/chompjs) | MIT | Parses JavaScript object literals from HTML (JSON-LD hidden in JS assignments, config blobs) into Python structures. Covers /crawl's JSON-LD blind spot. | Benchmark |
| **selectolax** (rushter/selectolax) | MIT | C-bound Modest/Lexbor HTML5 parser with CSS selectors; reported 2-10x faster than lxml node lookups. Relevant to cold CLI 316ms and the batch warm path (currently python-lolhtml+lxml). | Benchmark (parse hot path) |
| **html5-parser** (kovidgoyal/html5-parser) | Apache-2.0 | Fast C-based standards-compliant HTML5 parsing for Python; the other hot-path candidate next to selectolax. | Benchmark (parse hot path) |

Not carried forward (licensing or scope): seleniumbase (evasion, overlaps patchright),
proxy-chain (AGPL, infra not extraction), rs/trafilatura-rs (already vendored at
`0d9439ad8a17403f38c581b7b772ed5e61eb877c`), camoufox (anti-detect browser, ethics + scope),
requestium (stale).

---

## 3. AnyCrawl (any4ai/anycrawl, formerly any4ai/AnyCrawl — same repo)

**Repo state:** MIT license, Node.js/TypeScript monorepo, active (last commit 2026-12-16,
docs + sponsor PRs). No benchmark harness anywhere in the tree (verified: `git ls-tree -r`
filtered for bench/benchmark/performance = 0 files).

### (1) What it actually does (from source)

Monorepo with `apps/api` (Express-like controllers: Scrape/Crawl/BatchScrape/Dataset/Monitor/
Search/Webhooks/ScheduledTasks + auth, credits, plan-limit middlewares), `packages/scrape`
(the engine), `packages/ai` (LLM agents), `packages/libs` (markdown conversion, cache,
proxy, scheduler), `packages/db` (Drizzle + Postgres + S3 object storage), `packages/search`,
`packages/js-sdk`, `packages/template-client` (sandboxed site-specific JS templates),
`apps/docs` (Next.js).

The extraction core (`packages/scrape/src`):
- `engines/Base.ts` (~89KB, the actual fetch+extract engine), with `Engines.ts`,
  `EngineConfigurator.ts` (~46KB) for per-site config (selector/transformer overrides loaded
  from the `configs` repo and cached), plus Cheerio/Playwright/Puppeteer engine
  implementations and a `CloakBrowser` layer for fingerprint/stealth handling.
- `core/DataExtractor.ts` (26KB): orchestrates extraction; `LLMExtract` (schema-based
  structured extraction), `LLMSummary`, `LLMOCR` agents; **MarkdownOCR** — an OCR pass over
  page images whose text is injected after the image in the markdown output (default
  `ANYCRAWL_OCR_CONCURRENCY=5`), gated by `ANYCRAWL_ENABLE_OCR`.
- `core/transformers/HTMLTransformer.ts` (17KB): main-content transformer. Always removes
  `script,style,noscript`; a curated `EXCLUDE_NON_MAIN_TAGS` list (header, footer, nav,
  aside, modal, ads, language selectors, social, cookie banners, related-content, `.sidebar`
  ...) plus `FORCE_INCLUDE_MAIN_TAGS` (`#main`, `main`, `[role=main]`, `.main-content`,
  `article`, `.post-content`, swoogo-*). Note: `nukitori`/`.widget` deliberately NOT
  excluded — they learned Firecrawl's mistake of dropping widgets that contain main text.
- `packages/libs/src/html-to-markdown.ts`: TurndownService + turndown-plugin-gfm; heading
  level normalization, bullet/ordered-list normalization, whitespace collapsing, code-fence
  wrapping, link cleanup (deduplication, empty-alt, skip-to-content removal), image
  spacing rules. This is the highest-quality HTML-to-markdown pipeline in the three repos.
- `managers/Cache.ts`: two-part cache key (urlHash + optionsHash), `CacheItem` with
  `CacheItemStatus`/`RetrievalMethod`, max_age semantics with DB + S3 content separation,
  `shouldCache` guard rejecting empty content, `Cache::CacheControl` object for
  recrawl/rescrape policies.
- `utils/smartWait.ts`: `smartWaitForDOMStable(page, domain)` — **per-domain cached DOM
  stability timing** (average wait time per domain) with networkidle/domcontentloaded
  fallbacks. This is the piece that attacks browser cold start.
- `utils/autoEngine.ts`: scores raw HTML heuristics (presence of dynamic markers, empty
  body, etc.) to pick Cheerio vs Playwright/Puppeteer without launching a browser.
- `managers/Proxy.ts` (~43KB), `managers/Scheduler.ts` (~90KB), `managers/WorkerManager.ts`,
  `solvers/CDPTurnstileSolver.ts` (~62KB, Cloudflare Turnstile solving), `challenges/cloudflare/`
  (challenge detection + recovery), `utils/lazyEngineManager.ts`.

### (2) Strongest technical contribution

The extraction *pipeline*: autoEngine scoring (HTML-only engine selection) → HTMLTransformer
(main-content list) → Turndown markdown with aggressive cleanup → optional MarkdownOCR. The
`smartWait` per-domain timing cache and the HTMLTransformer's Firecrawl-lesson (don't
over-exclude) are the two most reusable design patterns in the repo.

### (3) What it does better than /crawl

- **Browser cost:** autoEngine + smartWait + CloakBrowser reuse mean Playwright is only
  launched when the HTML heuristic says JS is needed; per-domain wait times are cached.
    /crawl's browser cold start is a flat 1.45s per page.
- **Markdown quality:** the html-to-markdown pipeline (list heading/bullet normalization,
  code-fence wrapping, skip-to-content link removal, whitespace rules) produces better
  LLM-ready markdown than trafilatura's plain-text output.
- **Cache semantics:** `max_age`, `recrawl/rescrape` policy, two-part hash, empty-content
    guard. /crawl's diskcache is simpler.
- **Structured extraction:** LLM agents with JSON schema extraction, batch scrape, search,
  monitors — product-management surface /crawl does not aim at.

### (4) What /crawl does better

- /crawl is a local, single-process, dependency-light Python library with Rust accelerators
  (trafilatura-rs); AnyCrawl is a hosted SaaS (billing, API keys, credits, plans, webhooks,
  Redis + Postgres + S3, Next.js docs) that is unusable as a library.
- /crawl's extraction is deterministic and measured (0.9308 WCXB dev F1); AnyCrawl has
  **no published benchmark numbers** and no benchmark harness in the repo, so none of its
  "high-performance" claims are checkable.
- /crawl's throughput (~340 URLs/s batch warm) is measured; AnyCrawl's "multi-threading /
  multi-process" README claim refers to Node workers, not measured extraction throughput.
- /crawl's browser layer (patchright + curl_cffi fallback) is simpler than the
  Proxy+Scheduler+WorkerManager+BullMQ (~200KB of orchestration) AnyCrawl needs for its SaaS.

### (5) Best reusable technique (concrete)

1. `packages/scrape/src/utils/smartWait.ts` — `smartWaitForDOMStable(page, domain)`: cache
   the average DOM-stabilization wait per domain, reuse it on subsequent pages, fall back to
   networkidle/domcontentloaded. Directly attacks /crawl's 1.45s browser cold start (warm
   browser + cached wait = smaller per-page cost). ~60 lines, MIT.
2. `packages/scrape/src/utils/autoEngine.ts` — HTML heuristic engine scoring before browser
   launch. /crawl currently decides by content-type/crawl-depth only; a cheap HTML-signature
   heuristic (frames, script count, empty-body marker) would avoid browser launches entirely
   on most article pages.
3. `packages/libs/src/html-to-markdown.ts` — the Turndown-based pipeline with its
   post-processing rules (skip-to-content link removal, empty-alt, whitespace collapsing,
   code-fence normalization). ~200 lines, MIT.

### (6) Weakest architectural decision

Everything non-extraction is SaaS plumbing: `apps/api` controllers + auth/credits/
plan-concurrency middlewares, `ScheduledTasksController` (CronParser cron expressions with
timezone metadata), `MonitorManager`/`ProgressManager` (BullMQ + Redis + Postgres + S3 object
storage), webhooks, an SDK, a Next.js docs site, and per-tier plan limits
(`ANYCRAWL_API_PLAN_LIMITS_ENABLED`, concurrency 2/5/20/50 by tier). Roughly 80% of the repo
is hosted-service infrastructure around the ~15% that is extraction. Second: the Cloudflare
Turnstile solver (`solvers/CDPTurnstileSolver.ts`) is a cat-and-mouse evasion module whose
maintenance burden will always exceed its extraction value.

### (7) Notable PRs/issues (with numbers)

- #142 (merged 2026-12-16) — Dockerfile labels.
- #134 (open) — You.com as a search engine option.
- #141 (closed) — Moli browser integration.
- #132 (closed) — avoid logging DB connection on API startup; #133 (closed) — db startup error
  logging. Both show the DB-lifecycle fragility of the SaaS layer.
- Changelog v1.2.0/v1.2.1 (2026-09-20) — dataset retention policies; v1.1.0 (2026-09-19) —
  per-plan limits, plan-guard middleware, seeded crawl dedup. All SaaS-layer changes.

### (8) Reproducibility of performance claims

**Not reproducible, and I verified:** the README claims "high-performance multi-threading /
multi-process" and no benchmark files, results, or numbers exist anywhere in the repo (checked
the full recursive tree). There is nothing to re-run; treat every AnyCrawl speed statement as
unmeasured marketing until they publish a harness.

### (9) License

**MIT** (MIT License, AnyForAI). Copying `smartWait.ts`/`autoEngine.ts` into /crawl (Python)
is a reimplementation under MIT; keep the header attribution.

### (10) Verdict

**REIMPLEMENT** — do not adopt or fork the repo (an unportable Node hosted-SaaS with zero
measured benchmarks and an evasion-maintenance treadmill), but reimplement three small MIT
algorithms: `smartWait.ts` per-domain DOM-stability cache (browser cold start), `autoEngine.ts`
HTML heuristic scoring (avoid unnecessary browser launches), and the skip-to-content /
whitespace cleanup rules from `html-to-markdown.ts` (markdown quality for the WMB mode).

---

## Summary: what to do next

1. **Adopt WCXB as /crawl's canonical regression suite** (`bench/arsenal_c_ecosystem.py` already
   imports its scorer). Before making any test-set claim: exclude the 139 dev/test-overlap
   pages (#3) and the 7 GT-missing pages (#2). Recompute, don't cite, its published baselines
   (the shipped 5-page results file does not reproduce: aggregate P/R/F1 mismatch the repo's
   own word_f1 on its own payloads).
2. **Benchmark the five mined candidates** (price-parser, extruct, chompjs, selectolax,
   html5-parser) on the 119 dev product pages; price-parser is the strongest single hit for
   the e-commerce weakness.
3. **Port two small AnyCrawl techniques** (`smartWait` per-domain wait cache, `autoEngine`
   HTML heuristic scoring) into /crawl's browser layer; both are MIT, ~60 lines, no SaaS
   required.
