# Below-Zero Repos Group 1 — Obscura, PageSift, trawl

Research date: 2026-12-26. All findings from cloning the repos at their current HEADs and reading
source (Cargo.toml, Rust/Go source, committed benchmark data), cross-checked via the GitHub API
(stars, license, issues, PRs). /crawl context: trafilatura 2.4.0 core + trafilatura-rs + C
accelerators, curl_cffi transport, WCXB dev-set F1 0.9308 on a 60-page sample, ~340 URLs/s batch
warm. Weaknesses under test: e-commerce product entity extraction, browser cold start 1.45s,
cold CLI 316ms.

## Verdict summary

| Repo | Stars | License | Strongest haul for /crawl | Verdict |
|---|---|---|---|---|
| obscura | 44.8k / 3.6k forks | Apache-2.0 | Worker recycle policy + single-thread CDP watchdog + partial-document salvage | **PORT** |
| pagesift | 327 / 41 forks | Apache-2.0 (NOTICE) | Anchor-based selector relocation (e-commerce) + statistical wait-cap learning | **PORT** |
| trawl | 2 / 0 forks | **None — "TBD"** | Tiered escalation + persistent host→tier learning + soft-block detection (ideas only) | **REIMPLEMENT** |

Neither Obscura nor PageSift should be adopted wholesale: Obscura is a browser engine, not an
extraction engine, and PageSift's extraction core is a clean-room reimplementation of trafilatura's
own heuristics that scores slightly *below* trafilatura on AEB. The portable value is in their
supporting machinery.

---

## 1. obscura — h4ckf0r0day/obscura (HEAD ~v0.2.9, pushed 2026-12-23)

### (1) What it actually does

A Rust headless-browser engine, not a scraper. Source (`crates/` workspace):
- `obscura-js` embeds V8 via `deno_core` (`crates/obscura-js/src/runtime.rs`, 31k lines) and runs real page JS.
- `obscura-dom` implements a DOM on `html5ever` (`crates/obscura-dom/src/tree.rs`, `tree_sink.rs`).
- `obscura-cdp` is its *own* CDP server implementation (not a chromedp wrapper).
- `obscura-render` (optional feature) owns layout/paint with vendored `taffy` + `tiny-skia` + `ab_glyph` for raster PDF/screenshot export without Chromium.
- `obscura-net` is the HTTP layer (reqwest core, optional `wreq`/BoringSSL transport under `--stealth`, PGL tracker blocklist in `crates/obscura-net/src/blocklist.rs`).
- `obscura-cli` runs `fetch`/`scrape`/`serve`; `serve` is a CDP load balancer over forked worker processes with a recycle policy.
- Extras: `obscura-ssrf` SSRF guard, `obscura-webgl` native WebGL sandbox, `obscura-mcp`.

Its markdown conversion is a naive recursive JS walker over `document.body`
(`crates/obscura-js/src/markdown.rs`, `HTML_TO_MARKDOWN_JS`): no boilerplate removal, no
link-density arbitration, bounded recursion depth 128 with an explicit stack overflow guard. It is
a *DOM-to-text* converter, not a content extractor.

### (2) Strongest technical contribution

Real JS execution with a no-Chromium process model at scraping-relevant latency. The pipeline is
owned end-to-end: custom DOM, custom layout/paint, custom CDP, embedded V8, with per-op catch_unwind
wrapping so JS panics degrade to errors instead of aborting the process (documented in the workspace
`Cargo.toml` profile comment). Production hardening of this idea is real: `crates/obscura-js/src/cdp_watchdog.rs`
bounds every in-flight V8 command with one long-lived watchdog thread instead of thread-per-command,
which it states adds ~240us per command on the hot dispatch path.

### (3) What it does better than /crawl

- Per-page load latency on static/JS pages (README benchmark table): 51/84/78ms vs ~500/800/700ms for Chrome. Fresh-process-per-page is its *worst case* and it is still fast.
- SSRF protection, tracker blocklist, and `--stealth` (wreq/BoringSSL TLS fingerprint + canvas/audio noise) are first-class, single-binary.
- PDF/screenshot via an in-engine render pipeline rather than an external browser.

### (4) What /crawl does better

- /crawl is an *extraction* engine with a real content-quality core (trafilatura F1). Obscura's markdown path is a raw DOM walker with no boilerplate logic, so using it as the extraction backend would drop /crawl's WCXB 0.9308 toward a naive-output regime.
- Obscura's throughput model is a browser; /crawl's trafilatura-rs batch warm (~340 URLs/s) is ~an order of magnitude beyond anything a per-page JS engine sustains.
- Obscura has no reading-mode, no metadata/date logic, no reading-time heuristics.

### (5) Best reusable technique

`crates/obscura-cli/src/pool.rs` — `RecyclePolicy { max_connections, max_rss_mb, max_age }` with
`reason()` choosing the first exceeded threshold (including /proc VmRSS sampling via `rss_mb`). This is
the clean answer to /crawl's browser cold-start bloat: recycle workers on connection count/RSS/age
rather than per-request, keeping a warm browser pool alive while bounding memory growth.

Supporting haul: `crates/obscura-net/src/document_progress.rs` — `InterruptedDocument` salvages the
body-so-far (method, referrer, `body_complete` flag, `Cancelled`/`BodyTimeout` cause) when a
navigation is interrupted, instead of discarding the response. Directly reusable for /crawl timeout
recovery on partial HTML.

### (6) Weakest architectural decision

Splitting into a 10-crate workspace where the browser is the product means the *scraping* fast path is
an afterthought: the only zero-JS path is the `fetch` raw-body stream ("bypasses the JS/DOM layer"),
and main-content extraction lives in a JS walker rather than in the Rust extraction layer. For an
agent-automation audience this is correct; for a content-extraction audience it is an engine with
no reading mode.

### (7) Notable PRs/issues

- PR #25 (merged) — "five Playwright drop-in compatibility patches".
- PR #20 (merged) — per-worker timeout to prevent indefinite hangs.
- PR #2087 (open) — fix Worker timers off page overrides.
- Issue #2044 (open) — `Worker.postMessage` re-enters a page-patched `window.setTimeout`, unbounded recursion; aborts on v0.2.7, page script never completes on v0.2.9.
- Issue #2085 (open) — textarea text not painted with percentage widths / stretched grid items.
- 44.8k stars, 3.6k forks; actively developed (pushed 2026-12-23).

### (8) Are its performance claims reproducible

Partially, with caveat. The 51/84/78ms-vs-Chrome table lives in the README; the harness is in the
separate `obscura-benchmark` repo (`compare/head-to-head.py`), which I read on GitHub: it launches a
fresh process per page (obscura's worst case), counts only runs that produced a fully rendered DOM,
reports median wall-clock and peak RSS via `time -v`, and pins the Chrome binary. So the methodology
is sound and rerunnable — but I did not run it: the numbers are page-load latencies, not process
cold-start, and the binary needs a ~5-minute V8-from-source build. I verified the harness and its
fairness argument exist; I did not reproduce the numbers.

### (9) License

Apache-2.0 (workspace `license = "Apache-2.0"` plus root `LICENSE`). Copying is legally fine.
Note: `deny.toml` exists (cargo-deny config) and the repo is buildable from vendored deps — no
encumbered blobs seen.

### (10) Verdict: PORT

Obscura is Apache-2.0 and its pool-recycle policy (`RecyclePolicy`) plus `InterruptedDocument`
partial-salvage are small, well-tested units that map directly onto /crawl's 1.45s browser cold
start and timeout recovery; adopting the whole V8 browser stack would swap /crawl's cheap
trafilatura-rs path for a heavy engine that does no content extraction.

---

## 2. pagesift — YOLOW92/pagesift (v1.8.1, pushed 2026-12-06)

### (1) What it actually does

A Rust ingestion engine (37 crates) with a Firecrawl v1/v2-compatible HTTP API, Jina Reader API, MCP,
Python/Node/Rust/C bindings. Per `docs/` and source: main-content Markdown extraction (the core is
upstream crate `yolowhtml` 0.2.0, pulled from crates.io — not vendored in this repo),
`pagesift-net` fetching, `pagesift-cdp` browser tier (own CDP client, not chromedp, with
`BrowserPool` + `PrivateNetworkGuard` SSRF guard), `pagesift-extract` for schema/structured
extraction, `pagesift-pdf`/`pagesift-office`/`pagesift-ocr` for documents, and a `resolve` /
`context` system (`pagesift-engine`) that verifies claims against archived evidence with a
seven-layer deterministic checker.

### (2) Strongest technical contribution

`crates/pagesift-extract/src/relocate.rs` — anchor-based selector relocation for structured
extraction. Business identity (`data-product-id` etc.) is mandatory; DOM `id` and text are
deliberately not guessed. `Anchor::capture` requires exactly one match; `Anchor::locate` returns an
explicit `Relocation::{Exact, Relocated, Missing, Ambiguous}` and *always* rejects duplicate
identities, even when the original selector still matches a different item. This is the
missing piece for /crawl's "e-commerce product entity extraction is basic" weakness: CSS
selector drift across site redesigns is precisely how product extraction rots.

### (3) What it does better than /crawl

- Throughput on main-content extraction: AEB p50 0.59ms vs trafilatura 15.2ms (their committed
  `benchmarks/common/fresh/results/2026-10-22/extract/aeb-scores.txt`); 614 vs 90 pages/s at 16
  workers on the 0.80 head-to-head.
- Selector-memory structured extraction (relocation above) — /crawl has nothing equivalent.
- Breadth: PDF/Office/OCR, Firecrawl-compatible API, persistent context/resolve. The Firecrawl
  compatibility surface is a distribution advantage /crawl lacks.
- Statistically learned wait caps (`crates/pagesift-cdp/src/learn.rs`): every hardcoded wait
  (network silence, shell grace, idle-browser retention) becomes a `WaitCap` shrunk by Wilson upper
  bounds on truncation-aware completion data, with periodic exploration so limits can grow back —
  the principled answer to /crawl's timeout tuning.

### (4) What /crawl does better

- Extraction quality at the top: on AEB, trafilatura (their competitor, 2.3.1) scores 0.949 F1 vs
  pagesift 0.939 — trafilatura still wins. PageSift's core is a clean-room reimplementation of the
  same heuristics and lands slightly behind.
- /crawl's WCXB claim (0.9308 on a 60-page dev sample) exceeds pagesift's committed WCXB 0.866
  (150-page test split), though the samples differ in size, so this is directional not decisive.
- Maturity surface: pagesift is at 55 releases in ~6 weeks (created 2026-10-20); its docs contain
  explicit version-drift and harness-artifact notes (e.g. the 16-worker PDF 142 vs 526 row was a
  harness artefact). /crawl's trafilatura lineage (2.4.0) is the more battle-tested parser.

### (5) Best reusable technique

`crates/pagesift-extract/src/relocate.rs` (whole file, ~100 lines of clean, focused code): the
`Anchor { selector, identity_attribute, identity, tag }` capture/locate protocol and the
`Relocation` enum with duplicate-identity rejection. For e-commerce entity extraction this is the
highest-value single technique in any of the three repos. Second choice: `crates/pagesift-cdp/src/learn.rs`
`WaitCap` learning if /crawl wants learned timeouts instead of fixed budgets.

### (6) Weakest architectural decision

Version chaos as a stability strategy: 55 releases in six weeks, version numbering that jumped
0.20 → 0.30 → 0.70 → 0.80 → 1.4 → 1.8, a "history" tree of frozen 0.70 scripts that "cannot be
rerun as they are", and Docker benchmark images that were deleted. The `benchmarks/README.md` itself
documents frozen manifests with stale paths (`bench/data/…`) that only resolve behind a symlink.
For an extraction engine this churn is a maintenance liability for anyone depending on it, and
their own README admits the run history is partially unreproducible.

### (7) Notable PRs/issues

- PR #10 (merged) — "fix(net): gate x86 SIMD constants on x86_64".
- PR #4 (merged) — crawl: include `section/` subpages when starting from section.html.
- PR #3 (merged) — config: read `~/.config/pagesift/pagesift.toml` by default.
- Issue #5 (closed) — CLI panics with 'Broken pipe' when output piped to head.
- Issue #8 (open) — Google CSE backend dies 2027-01-01, add Keenable replacement.
- 327 stars, 41 forks, Apache-2.0.

### (8) Are its performance claims reproducible

Yes, in methodology, with dataset caveats. Committed results exist per domain
(`benchmarks/common/fresh/results/2026-10-22/extract/aeb-scores.txt`, `firecrawl-scores.txt`,
`firecrawl-throughput.txt`), competitor versions are pinned (trafilatura 2.3.1, crawl4ai 0.9.5, …)
in the same tree, and every domain README gives exact rerun commands plus a dry-run transcript from
2026-10-27. The catch: full datasets live in `benchmarks/data/`, which is gitignored, so a complete
rerun needs the WCXB/Firecrawl snapshot downloads. I verified the result files and harness are
present and the claims (0.939 AEB F1, 0.59ms p50) match the committed data; I did not rerun
benchmark scoring.

### (9) License

Apache-2.0 (root `LICENSE`). IMPORTANT: the repo carries a detailed `NOTICE` file crediting
trafilatura, Mozilla Readability, htmldate, courlan, Heritrix and Scrapy — for *ideas, rules and
data*, explicitly "no source code included; algorithms reimplemented in Rust". The trafilatura
heuristics live in the external `yolowhtml` crate (crates.io, Apache-2.0), not in this repo, so
copying `pagesift-content` alone is incomplete: the core you would be copying belongs to a
different published crate. Still fine to study and port the *relocation/learning* machinery, which
is theirs.

### (10) Verdict: PORT

PageSift's anchor-based selector relocation (`relocate.rs`) and learned wait caps (`learn.rs`)
are Apache-2.0, self-contained, and attack /crawl's two named weaknesses directly; adopting the
whole engine is wrong because its extraction core is a trafilatura reimplementation that scores
0.01 below trafilatura on AEB, so /crawl would swap its proven parser for a slightly worse duplicate
in exchange for a 6-week-old 55-release surface.

---

## 3. trawl — jeffdhooton/trawl (v0.8.5, pushed 2026-05-12)

### (1) What it actually does

A single Go binary, "local-first web scraping for AI agents": tiered fetch (HTTP → Chromium via
chromedp), BFS crawl, sitemap parsing, CSS-selector schema extraction (`internal/extract/extract.go`
— P0, selectors only, XPath/JSONPath explicitly deferred), markdown conversion, screenshots, PDF
engine (`pdftotext` → `-layout` → `pdftoppm`+tesseract), MCP server, persistent frontier, per-host
politeness, TLS fingerprint matching (`--tls-match chrome` via uTLS) and in-page stealth patches
(`internal/engine/stealth.js`: canvas/audio fingerprint noise, `window.chrome` shims, webdriver
defense). Working tiers are HTTP and Chromium only; Lightpanda was measured and deferred.

### (2) Strongest technical contribution

`internal/validity/validity.go` — a soft-block detector layered into the fetch pipeline: a 200 OK
challenge wall (Cloudflare "Just a moment"/Turnstile, Akamai, DataDome, Incapsula, PerimeterX,
recaptcha) is recorded as `SoftBlock {vendor, marker}` with `Valid=false, Escalate=true`, so the
router escalates instead of recording a false success — and the signal survives even when a later
tier succeeds ("tier 1 got walled but tier 2 saved us"). Before this, challenge walls were silently
counted as successes. Layered validity heuristics (status → content-type → body size → SPA shell
detection → selector contract) are also a clean, cheapest-first design.

### (3) What it does better than /crawl

- Escalation semantics: trawl treats "HTTP body is a challenge wall or an SPA shell" as a *retry
  signal*, not a success. /crawl's curl_cffi transport has no equivalent (a Cloudflare wall parses
  as a valid page).
- Persistent, cheapest-engine-first routing (`internal/tierlearn`): host→tier cache in Badger
  (`internal/tierlearn/tierlearn.go`, single-observation most-recent-wins, NopCache fallback when
  the DB is locked) means a warm run routes straight to the tier that worked last time — this is
  the exact mechanism that would shrink /crawl's 1.45s browser cold start by only ever paying it
  for hosts that need it.
- Politest-first default, per-host rules, proxy rotation on block codes, resume-able persistent
  frontier, retry/backoff, and per-domain sticky proxies are all production-grade features
  trafilatura-style batch fetchers usually bolt on ad hoc.
- Their benchmark-first process: `docs/BENCHMARK.md` has a falsifiable decision rule (skip
  Lightpanda if chromium escalation <10%), required artifacts (stats.json with tier_distribution,
  results.jsonl, dead_letter.jsonl), and a dated decision log (`docs/DECISIONS.md`) that records
  what the data said. Lightpanda was genuinely measured and deferred at 10.54% on n=579.

### (4) What /crawl does better

- Extraction quality by orders of magnitude: trawl's extractor is CSS selectors + go-readability
  (`codeberg.org/readeck/go-readability`), no content-quality model, no reading mode. On any
  content benchmark /crawl's trafilatura core would dominate it.
- Speed at scale: /crawl's ~340 URLs/s batch warm vs trawl's published ceiling. Trawl has no
  throughput benchmark of its own (the only committed data is a 10-URL PDF smoke run), and its
  per-page model — escalate through Chromium with a 1s polite wait per host — sets the floor, not
  the ceiling. /crawl's trafilatura-rs path dominates any browser-tier model for static HTML.
- Document intelligence: /crawl's trafilatura 2.4.0 reading-mode heuristics and metadata logic
  have no counterpart in trawl.

### (5) Best reusable technique

`internal/tierlearn/tierlearn.go` — the persistent host→tier cache with a `Cache` interface
(`Preferred`/`Observe`/`Close`), `NopCache` fallback on `ErrLocked` (Badger holds an exclusive
lock; parallel runs must still make progress), and a write-serialized `Observe` path. It is
~100 lines of clean Go and the learning model is honestly documented with its own limitation
(single-observation overwrite can't self-correct an SPA→SSR migration). Pair it with
`internal/validity.go`'s `SoftBlock` marker list as the escalation trigger.

### (6) Weakest architectural decision

Tier learning with a single observation, most-recent-wins, on a persistent cache with no TTL and no
negative signal. Their own header comment admits the edge case: if the learned preference sends
everything to Chromium, HTTP is never retried on that host, and the cache cannot self-correct if
the site migrates to SSR; the documented escape hatch is "delete the cache file". It is a good
warmup heuristic; it is not a control policy. /crawl would want a decaying preference or periodic
re-probe, not last-writer-wins on an unbounded keyset.

### (7) Notable PRs/issues

None. The GitHub API returns zero issues and zero pull requests — 2 stars, 0 forks, single author
(Jeff Hooton, `hooton.codes`). Every commit is authored by one person. Notable commits instead:
v0.8.5 `--browser-path`/`--browser-arg` flags; v0.8.2 canvas/audio fingerprint noise; v0.8.1
soft-block detection; v0.8.0 MCP server; v0.7.0 PDF engine.

### (8) Are its performance claims reproducible

Mostly not. The headline decision data — "10.54% chromium escalation on n=579" (CLAUDE.md) that
closed the Lightpanda middle tier — is *not* committed: `find bench -name stats.json` returns only
`bench/pdf/results-20260414-143529/stats.json` (a 10-URL PDF smoke run). The Phase 0 harness
(`bench/phase0/run.sh`) exists and its required artifacts (stats.json with tier_distribution,
results.jsonl, dead_letter.jsonl) are documented in `docs/BENCHMARK.md`, but the Run D stats that
drove the decision were not preserved, so the 10.54% figure is unverifiable from the repo. What is
verifiable: the PDF bench result file (10 URLs, 8/10 no-OCR success, 10/10 with OCR, tesseract
rescued 2), and the 50-URL 4% escalation smoke test (also not committed).

### (9) License

**No license at all.** No LICENSE file, no SPDX identifiers in any `.go` file, and `README.md`
§License says "TBD". Copyright defaults to all-rights-reserved for the sole author. Any code
reuse — even a small function — is legally blocked. Only ideas and architecture may be carried
over, re-derived from reading the code.

### (10) Verdict: REIMPLEMENT

Trawl's tiered escalation, soft-block detection, and persistent tier-learning cache are exactly the
pattern /crawl needs to fix its 1.45s browser cold start, but its license is "TBD" with no
`LICENSE` file and no SPDX identifiers, so copying any code is off the table; the algorithm must be
reimplemented from the documented design, not ported.

---

## Cross-cutting takeaways for /crawl

1. **Escalate on challenge walls, never count them as success.** trawl's `SoftBlock` marker list
   is a 30-line checklist; /crawl's curl_cffi path currently accepts the body as content.
2. **Learn the cheapest tier per host, persistently.** trawl's `tierlearn.Cache` + pagesift's
   `Learn`/`WaitCap` show the two flavors (state machine vs statistics); /crawl's 1.45s cold start
   is a routing problem before it is a speed problem.
3. **Fix extraction rot with anchors, not selectors.** pagesift's `relocate.rs` is the answer to
   "e-commerce product entity extraction is basic": capture a stable business identity, relocate by
   identity, and treat `Ambiguous` as a hard error.
4. **Recycle browser workers on RSS/age, not per request.** obscura's `RecyclePolicy` bounds the
   warm-browser pool that makes tier 3 cheap.
5. **Keep benchmark claims committed.** PageSift and obscura both keep harness + dated results;
   trawl did not, and its core decision is now unverifiable. Whatever /crawl claims next should
   include the pinned commit and the result file.

## Reproducibility index (what I could and could not verify)

| Claim | Status |
|---|---|
| obscura 51/84/78ms vs Chrome ~500/800/700ms | Harness verified on GitHub (`obscura-benchmark/compare/head-to-head.py`, cold-process-per-page, validated runs); numbers not independently re-run (needs V8-from-source build) |
| pagesift AEB 0.939 F1, p50 0.59ms vs trafilatura 0.949 / 15.2ms | Committed result files read (`aeb-scores.txt`); harness + pinned versions present; full rerun needs gitignored datasets |
| pagesift WCXB 0.866 vs trafilatura 0.839 | From committed 0.80 head-to-head report (trafilatura 2.3.1; /crawl runs 2.4.0 — not directly comparable) |
| trawl 10.54% chromium escalation (n=579), Lightpanda decision | **Not reproducible** — stats.json not committed; only the 10-URL PDF stats.json exists |
| trawl PDF bench 8/10 → 10/10 with OCR | Verified in committed `bench/pdf/results-20260414-143529/stats.json` |

*Skipped / not checked: building any of the three projects (V8 build ~5 min, Go build, and pagesift's 37-crate release build), and /crawl-side benchmarks — this report is repository intelligence only.*
