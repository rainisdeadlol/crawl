# Changelog

All notable changes to this project are documented in this file.
The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/).

## [0.2.3] - 2027-01-01

### Added

- Structural documentation gate (`make readme-check`): broken links, fences,
  image alt text and heading order now fail CI like a broken build.
- DNS re-check race disclosed in SECURITY.md as a known limitation with the
  fix direction.

### Changed

- README rewritten: same numbers and claims, a third of the length, batch
  throughput quoted as the measured 213-345 pages/s range across two days
  instead of a single-day figure.
- Benchmark plates redrawn in the stone-monochrome system; the TRACE metric
  label now reads "status-level access".
- ROADMAP: removed the runtime-configuration item (shipped in 0.2.2's config
  layer); CONTRACT: sentinel-reasons heading no longer carries a stale
  section number.

## [0.2.2] - 2026-12-29

### Changed

- `patchright` 1.64.4 -> 1.66.1 and `pypdfium2` 5.16.0 -> 5.16.1. The render
  extra pin and its literal pin in `tests/integration/test_render_extra.py`
  move together with the runtime bump. The lock drops `pyee` and
  `typing-extensions`, which patchright 1.66.1 no longer pulls in; nothing
  in the repo imports either.

### Removed

- The `trafilatura-rs` Rust accelerator, its `CRAWL_RS_TRAF` switch and the
  dead `CRAWL_PARALLEL_PASSES` switch. The accelerator never shipped to a
  normal user: PyPI's 0.1.12 cannot patch trafilatura 2.4.0, and the
  byte-compatible build exists only as a git pin that pip and pipx ignore.
  When the pin did activate it produced nondeterministic output on ~1 page
  in 50 across processes (the comprehensive campaign's EXP-2 finding) on top
  of a prior heap-corruption observation, against a ~2x speedup on the
  extraction surface alone. The pure-Python extraction floor is the only
  path now, identical to what every pip install already ran. Reconsider when
  upstream publishes a deterministic PyPI release of the 2.4.0 port
  (upstream `main` is still at `0d9439ad8a`, checked 2026-12-27).

- Ten `crawl.toml` keys that no code read: `browser.engine`, `cache.mode`,
  `crawl.max_urls`, `crawl.respect_robots`, `crawl.retry_on_error`,
  `crawl.allow_local_fixture`, `output.mode`, `recovery.wayback`,
  `recovery.memgator`, `recovery.flaresolverr`. They were accepted,
  validated, and printed by `--print-config` as effective, and silently
  ignored by every run (the run shape, the cache directory and the
  environment switches are the working file surface). They are no longer in
  the schema: `--check-config` and every crawl now reject them as unknown
  keys instead of pretending they work. The same controls live in the CLI
  flags (`--mode`, `--cache-mode`, `--no-retry`, `--allow-local-fixture`,
  `--frontier`) and the environment table.

### Fixed

- `--print-config` now shows the values a run with the same argv would use:
  `--workers`, `--deadline` and `--worker-mode` flags override the config
  file in the printed view with a `# flag` source tag, and the run path
  applies `crawl.worker_mode` and `crawl.deadline_s` from `crawl.toml` when
  the corresponding flag is absent (they were accepted, printed, and
  silently ignored). Pinned by four tests in
  `tests/integration/test_cli.py`.
- `--mode metadata` ships `links` again, as the README's mode table always
  documented ("title, dates, authors, links").
- An unrecovered challenge wall (JS challenge or login) errors with what
  the render lane did - "a browser render ran and still found no readable
  text" or the render failure - instead of a bare "unusable content" row.
  The README Limits section states the same contract.
- `scripts/validate_results.py` no longer counts a bare page title as
  extracted content, so a JS shell cannot pass the completion gate.
- The sdist no longer ships internal research notes (`eval/research/`),
  generated bench fixtures, or campaign run data; the packaging excludes
  now match the "Research notes never ship" rule.

- `crawl serve` daemon robustness: a request whose argv makes the CLI exit
  via argparse (`SystemExit`, e.g. missing URLs) killed the whole daemon
  (`SystemExit` is a `BaseException` the handler's `except Exception`
  missed). The handler now converts it to a normal reply with the CLI's
  exit code; the usage text ships on the captured stderr. Pinned by
  `tests/unit/test_daemon_unit.py::test_handle_usage_error_returns_rc_not_daemon_death`.

### Added

- `crawl serve` + transparent daemon forwarding: `python -m crawl serve`
  runs the CLI in a long-lived process on a unix socket (0600, same-user);
  `python -m crawl <url>` with a live daemon forwards argv verbatim and
  prints the captured stdout, byte-identical to the direct CLI (verified
  per-round in `tests/integration/test_daemon.py`). Paired alternating
  measurement, cache bypass, 5 rounds: direct 1,212.9 ms vs daemon client
  140.1 ms median (8.7x, 1,073 ms saved per call; measured on a
  thermally-throttled box, so absolute values are inflated but the paired
  delta holds). `CRAWL_DAEMON=0` is the kill switch;
  `CRAWL_DAEMON_SOCKET` overrides the socket path. The daemon shares the
  per-host politeness budget and caches across calls. CLI logic moved
  verbatim from `crawl/__main__.py` to `crawl/cli.py` (console-script entry
  retargeted); `crawl/__main__.py` is a stdlib-only thin launcher and the
  `crawl` package resolves `crawl`/`crawl_many`/`crawl_frontier` lazily so
  the client never pays the heavy import chain.

- JSON-LD extraction: `fields["json_ld"]` carries the page's parsed
  `application/ld+json` blocks (invalid blocks are skipped, never fatal).
- `fields["image_variants"]`: every srcset candidate (img and `<source>`)
  plus the og:image URL, with descriptors kept. Responsive-image consumers
  no longer need to re-parse the page for the size list.
- `CRAWL_RAW_HTML=1`: opt-in `fields["raw_html"]`, the fetched body
  verbatim. Off by default: a page's source can dwarf the extracted content.
- `fields["degraded"]`: the reason when a 200 page's shipped text is really
  its no-script fallback or a parked-domain / soft-404 page. Absent on
  healthy rows.
- `CRAWL_WREQ_SOCKET`: the optional wreq fetch sidecar (a Rust daemon,
  Chrome 149 shape). Falls back to curl_cffi on any failure.
- `CRAWL_RENDER_WAIT=networkidle`: opt into the browser's own idle detection
  for a render (the bounded settle stays the default).

- `CRAWL_LOOP_DEBUG=1`: run the event loop in debug mode. Slow callbacks
  (default threshold 100 ms) are logged with the callable that blocked,
  which surfaces loop-blocking stalls inside batch workers that profilers
  cannot attribute. Off by default.
- `CRAWL_BROWSER_DAEMON=1`: opt-in daemon-held browser — `crawl serve` keeps
  one warm browser across requests, so JS-shell crawls skip the ~1.1 s
  browser launch after the first (paired alternating measurement: 1,675.5 →
  506.6 ms per daemon request). Cross-crawl isolation is proven per-crawl
  (fresh context per render): cookies, storage and cache never carry.
  Off by default; per-crawl launch lifecycle unchanged.
- `fields["see"]` (structured e-commerce extraction, on by default;
  `CRAWL_SEE=0` disables): commerce pages gain per-product records with
  `{value, source, confidence}` provenance per field. Non-commerce pages pay
  a raw-bytes prescreen (median 0.198 ms measured over 234 pages) and ship
  nothing.
- `CRAWL_CACHE_MEM=0`: disables the in-process hot LRU in front of the disk
  cache (default on; 64 entries, 512 KB body cap). The cache port is also
  memoized per directory, removing a 1.63 ms construction from every cached
  crawl (in-process cached replay now ~2.0-2.7 ms).

### Fixed

- The C link-density port divided `shortelems / elemnum` as integers, so a
  block with a majority (but not all) short links could be kept by C and
  dropped by the Python predicate. Float division now matches upstream.
  Found on WCXB dev page 4861 (`<div class="downloads">`, 5/6 short links).
- A page with an unclosed `<script>` could lose 99.8% of itself to the
  noise stripper and return a stub as `ok`: the strip now falls back to the
  raw document when it would leave under a quarter of the input. Measured
  on a real page: 7,060 -> 76,236 text chars, 0 -> 500 links.
- The cleaning undo could restore `<script>`/`<style>` text into the output
  (upstream trafilatura #1232, ported): the non-prose elements are removed
  before the undo snapshot.
- `CRAWL_OCR_MAX_PAGES` / `CRAWL_OCR_DPI` were registered but unread: the
  OCR caps now come from them (clamped), so long scans are recoverable.
- A DNS failure retried itself (socket and URL level) and spent the archive
  ladder on a name that cannot resolve: a dead domain now reports in ~2-10 s
  instead of 33.6 s, with the archive recovery kept.
- A failed opportunistic render no longer decorates a successful row with
  `render_error` (only genuine shells carry it).
- A connection reset during send (curl code 55) was treated as fatal instead of
  a transport retry: it is the send-side twin of code 56 (recv) and now gets
  the same two retries. `_RETRYABLE_CODES` is `{7, 28, 35, 55, 56}`; pinned by
  `tests/unit/test_full_cov_adapters_a.py::test_connection_reset_during_send_is_classified_for_the_transport_retry_budget`.
  This was the cause of the occasional `test_transport_retry.py` failure in CI
  (run 51639602101, 3.12: `curl: (55) Send failure: Connection reset by peer`).

### Changed

- Extraction is faster across the board this cycle: a C collapse pass, the
  lazy trafilatura import, a single text+markdown pass in the markdown
  surface, the parse hoist, the cached challenge check, and the upstream
  2.4.0-era prune/discard improvements. The batch steady state measured
  151 URLs/s on 2026-12-17 (3.9x the cycle's starting figure) and 340 URLs/s
  on 2026-12-24 (8.7x; `bench/results/20261224-pre-publish.json`).
- The extraction path now shares one parsed DOM across its read-only
  consumers (text surface, metadata, link surface, region detection), computes
  the prose-element set once per page instead of three times, and reads
  block text only for elements that keep it. Paired 25-page WCXB A/B:
  4106.0 -> 3645.1 ms (-11.2%), zero digest mismatches.
- Page titles prefer the page's H1 when the H1 is contained in the meta/head
  title and is at least 40% of its length, removing site suffixes such as
  "Headline | Site". Measured on 100 WCXB dev pages: exact title matches
  25 -> 55, 0 exact regressions. (Idea from miaozx/webparser commit 77ff47b.)
- The DOM surface and chrome helpers avoid duplicate work: chrome text is
  computed once per extraction instead of twice, link-role classification
  short-circuits skip links and checks shell ancestors with a tag set,
  absolute links skip `urljoin`, and own-text extraction skips empty
  container text nodes. Paired 4-round ABBA on 25 WCXB pages: -3.94%
  full-port median, 0/25 output digests changed.
- `_extract_base` reuses the DOM that `_extract_once` already parsed for the
  chrome ratio and trim instead of parsing the page a second time.
  Full 1,497-page WCXB dev: text F1 `0.8108 -> 0.8109`, 9/1497 text pages
  changed (5 better, 2 worse, 2 unchanged), 2 Markdown pages changed.
- `_lxml_surface` reuses a copy of the parsed DOM instead of re-parsing, and
  `_resolve_http` reuses the base URL's scheme and host for root-relative
  links. Parses per page: 4.4 -> 2.2 in the parse-caller probe.
- The profiling loop uses the page's real WCXB URL, reports calls per
  rep, owner, a cumulative ranking and a hot-calls list, and records
  `rs_active` / `trafilatura_rs_version` in history; its cron prompt asks for
  those fields.
- The public eval harness now runs against the public `/crawl` API instead of
  skipping for a private crawler: repo-root path fix, live challenge check,
  `engine_crawl` exposed in `eval/runner.py`, `docs/CONTRACT.md` section 12 for
  the pending/N/A reasons, temp output dirs in tests, a wheel built on demand
  for the license artifact gate, and a committed synthetic blind-corpus
  fixture for `local_judge`. The full suite now reports `1647 passed, 0
  skipped`.
- Dependency refresh: curl_cffi 0.17.0 -> 0.17.1 (status-line parsing fix,
  on-demand streamed responses on the `stream=True` fetch path), pypdfium2
  5.15.2 -> 5.16.0 (PDFium 8149 -> 8216), diskcache 5.6.3 -> 5.6.4 (release
  tooling only, no runtime change), python-dateutil 2.9.0.post0 -> 4.0.0
  (enables trafilatura-rs native date shortcuts).
- `trafilatura-rs` is now a normal runtime dependency, pinned to upstream
  `main` commit `0d9439ad8a` (the trafilatura 2.4.0 + lxml 6.2.1 port; PyPI
  0.1.12 predates it). `CRAWL_RS_TRAF=0` remains the kill switch. Markdown
  blank-line runs outside fenced code are normalized to one blank line, so
  the Python and Rust arms are byte-identical. Measured on 25 WCXB pages:
  `3320.6 -> 1985.5 ms` (1.67x), `0/25` output digest differences; on the
  1,497-page WCXB dev set: text and Markdown differing `0/1497`, wall
  `114.67 -> 65.43 s` (1.75x), text F1 `0.8108` both arms.
- The text and Markdown Rust passes run concurrently (`CRAWL_PARALLEL_PASSES=0`
  disables): both release the GIL and overlap at 1.5x on the pair, giving
  `1917.0 -> 1687.8 ms` (-12.0%) on the 25-page full extraction with 0/25
  output digest differences.
- `crawl.toml` now configures real runs: an unset environment switch takes
  the file's value (CLI > env > file > defaults).
- Extraction overlaps the Rust core with the independent DOM work: route data,
  region detection, the lxml floor, prose gates, surface fields, structured
  data and chrome text run on the main thread while the GIL-releasing Rust
  extraction runs in a worker (`CRAWL_OVERLAP_DOM=0` restores serial order).
  Paired ABBA on 25 WCXB pages, overlap alone: `1222.63 -> 988.22 ms`
  (-19.17%), 0/25 full-record digest differences.
- The default path calls the pinned trafilatura-rs core directly instead of
  its wrapper. The wrapper imported Python `trafilatura` even for covered Rust
  calls and rebuilt `body`/`commentsbody` trees that the result contract
  discards. A runtime eligibility guard keeps the Python fallback for any
  other (trafilatura, lxml) pair. Cold CLI `352.2 -> 266.1 ms` (-24.4%),
  100-page direct-vs-Python full-record differential: 0 differences.
- The catalog boilerplate strip counts facet ancestors once instead of running
  an XPath per ancestor per checkbox, uses set membership for the ancestor
  dedupe, and scans `//*[@role]` once. On the 820-checkbox page 2866.html the
  strip measured `60.11 -> 23.06 ms`; a 200-page byte differential against the
  old algorithm: 0 differences.
- Surface-field and route-data micro-cuts: unresolved anchors skip role and
  host work, same-origin links match by origin prefix instead of re-parsing,
  image slugs resolve their URL once, and route-data payloads walk once for
  both the prose and scalar passes while keeping the prose-first order.
- Operation Zero Milliseconds result on the 25-page full port
  (`bench/op_fullport.py --pages 25 --reps 5`, artifacts
  `bench/results/op-wcxb-25-before.json` and `op-wcxb-25-after.json`): sum of
  per-page medians `1308.59 -> 933.77 ms` (-28.65%), mean `52.69 -> 37.47 ms`
  (-28.89%), 0/25 full-record digest differences. The permanent opportunity
  ledger is `bench/OPPORTUNITIES.md`. Final battery: 1657 passed, 26 subtests
  passed, coverage 85.62%, EXIT=0.
- Duplicate DOM scans eliminated: `_chrome_ratio` is computed once per page
  unless `_catalog_lane_swap` returns a new record (44.19 -> 27.59 ms per
  25-page rep, 50 -> 29 calls), and `_page_metadata` uses one XPath scan
  instead of nine (33.78 -> 19.15 ms per 25 pages). `_surface_fields` resolves
  each raw URL once per page.
- `_prose_texts` is one pruned DFS instead of the 15-ancestor XPath predicate:
  standalone 74.38 -> 19.70 ms per 25 pages (3.7x), in-port 106.48 -> 43.57 ms,
  200-page differential 625.7 -> 191.8 ms with 0 output differences.
  Excluded ancestors (nav/header/footer/aside, hidden, display:none) and
  selected prose elements stop the descent, so only the tree outside prose and
  chrome is visited.
- Route-data mining compiles its patterns once, rejects short strings before
  normalization, and keeps the prose-then-scalar order: 200-page differential
  1187.9 -> 1091.3 ms (-8.1%), 0 differences.
- Operation Zero Milliseconds wave 2 final on the 25-page full port
  (`bench/results/op-wcxb-25-wave2.json`): sum of per-page medians
  `1308.59 -> 849.02 ms` (-35.12%), mean `52.69 -> 34.26 ms` (-34.98%),
  median `34.92 -> 22.40 ms` (-35.85%), slowest page 2866.html
  `318.64 -> 160.89 ms` (-49.51%), 0/25 full-record digest differences.
  Full battery: 1661 passed, 26 subtests, coverage 85.67%, EXIT=0.
- The `tenacity` dependency is removed; `crawl/adapters/http.py` carries the
  same jittered exponential retry loop, delay ceiling and transport cap.
  Paired alternating cold CLI: `315.7 -> 301.5 ms` (-14.2 ms), fresh
  `import crawl.__main__` process `290.0 -> 281.0 ms`. `uv.lock` and
  `pyproject.toml` updated.
- Microdata selects `descendant-or-self::*[@itemscope]` in libxml2 instead
  of iterating every element in Python: `36.85 -> 24.59 ms` per 25 pages
  (-33.26%), 0 output differences.
- `_is_pager_list` walks `iterdescendants("a")` and stops at 31 anchors
  instead of materializing every anchor of every `ul`/`ol` first:
  `13.99 -> 5.57 ms` over all lists of the 25-page sample (-60.15%), 0
  differences.
- Operation Zero Milliseconds wave 3 (paired alternating full-port rounds in
  the same box-state window): wave 2 tree mean sum of medians `1179.55 ms` ->
  wave 3 `1117.29 ms` (-5.28%), 0/25 full-record digest differences. Final
  wave 3 artifact: `bench/results/op-wcxb-25-wave3.json`. Full battery:
  1661 passed, 26 subtests, coverage 85.76%, EXIT=0.
- Route adapters in `crawl/pipeline.py` now load on first attribute access via
  `crawl/_internal/lazy_module.py` (49 modules; `_OFFICIAL_RECOVERY` builds on
  first use). Paired importtime total `222.9 -> 204.0 ms` (-18.9 ms), paired
  cold CLI `311.0 -> 297.5 ms` (-13.6 ms). Tests in
  `tests/arch/test_lazy_adapters.py` pin that a normal pipeline import does not
  load route adapters.
- `_surface_fields` runs one union media scan (reused by `images`,
  `image_variants` and `_image_metadata`) and caches shell-ancestor roles per
  parent element: component A/B `547.4 -> 471.7 ms` over 125 calls (-13.82%),
  0 output differences.
- `_lxml_surface` shares one `_region_roots`/cssselect pass between
  `structured_blocks` and `supporting_blocks`, and `_own_text` short-circuits
  leaf elements: `151.41 -> 148.31 ms` (-2.05%), 0 output differences.
- Operation Zero Milliseconds wave 4 full-port artifact:
  `bench/results/op-wcxb-25-wave4.json` (sum of medians 995.01 ms in the
  current slower box-state window, median 27.87 ms, mean 40.00 ms, 0/25
  full-record digest differences against the frozen baseline). Full battery:
  1665 passed, 26 subtests, coverage 85.75%, EXIT=0.
- Route-data filtering hoists `record.text.casefold()` out of the per-string
  comprehension (0496.html and 0272.html mine 150 strings each; one 25-page
  rep casefolded about 6.5M chars before). Pinned by the paired wave 5 run.
- `_surface_fields` adds `_SIMPLE_ABSOLUTE`: simple ASCII-host `http(s)://`
  URLs skip `urlsplit`; leaf anchors read `el.text` directly; the base origin
  lowercase is hoisted. Component 108.26 -> 99.89 ms over 25 pages (-7.73%),
  0 differences.
- `_block_text` reads `el.text` directly for leaf elements:
  `structured_blocks` 125.72 -> 119.70 ms over 25 pages (-4.79%), 0
  differences.
- Operation Zero Milliseconds wave 5 (paired alternating full-port rounds
  against the wave 4 tree `6792da2`): mean sum of medians `1039.67 ->
  963.86 ms` (-7.29%), 0/25 full-record digest differences. Wave 5 artifact:
  `bench/results/op-wcxb-25-wave5.json` (sum of medians 914.63 ms, median
  25.90 ms, mean 36.86 ms). Combining `structured_blocks` and `_prose_texts`
  into one DFS was prototyped and rejected (+10.29% slower, 2/200 output
  differences). Full battery: 1667 passed, 26 subtests, coverage 85.77%,
  EXIT=0.

- Documentation audit for the first public tree: the README fidelity figure
  is now the measured 60-page sample F1 (93.1%, best competing core 91.4%)
  instead of an untraceable 97.4%; the removed `[rs-steal]` extra,
  `CRAWL_RS_STEAL` and `CRAWL_ENGINE` are gone from the docs; the
  `crawl.toml` runtime wiring, the `--enhanced` flag and the full environment
  table are documented as shipped; ACKNOWLEDGMENTS/NOTICE match the current
  dependencies; the eval scoreboard is the 2026-12-24 run; `AGENTS.md` reads
  as agent notes for this repo; the public `.gitignore` no longer names the
  local agent state directory or the placeholder `<agent-dir>/` (local-only
  ignores live in `.git/info/exclude`).
- The source distribution now ships `eval/` too (tests/eval_harness imports
  it), and the hygiene test skips cleanly outside a git checkout instead of
  failing an sdist extraction.
- `bench/build_c.sh` wrote the link-density accelerator as
  `_link_density_accel_bin.so` while `crawl/_internal/link_density_accel.py`
  opens `_link_density_bin.so`: a fresh clone or CI therefore skipped the C
  link-density test and ran the Python fallback. The build script now writes
  the loader's name, pinned by `tests/arch/test_c_accelerator_names.py`, and
  its ASAN scratch directory `crawl/_internal/build-scratch/` is ignored so
  `make c-ext` leaves the tree clean.

### Removed

- The `rs-trafilatura` optional engine lane: the `[rs-steal]` extra,
  `CRAWL_ENGINE=rs|hybrid`, `CRAWL_RS_STEAL=1` and `crawl --engine`. That
  lane was not installed by default and was not byte-identical; `trafilatura-rs`
  now owns the accelerator role.
- Unwired/debug C exports in `link_density_accel.c` (`prose_text`,
  `dbg_subtree`, `dbg_collapsed`, `ld_deletions`) and stale "not wired"
  comments; the file now documents the real wired state.

## [0.2.0] - 2026-12-15

### Changed

- The render default is now `patchright` (full chromium) instead of
  `headless-shell`: three fewer detection tells (plugins, window.chrome,
  Notification permission) at ~0.9s more per launch. `browser.engine:
  headless-shell` restores the old default.

### Added

- Client-shape escalation: a 403 or 405 response retries once with an
  alternate curl_cffi shape (newest Chrome, then Firefox), charged to the
  same host bucket, before the block is believed. A failed alternate keeps
  the first record.
- Frontier link-following rounds (`--frontier N --depth D`): after the seed's
  discovered set, links found in crawled pages are followed for D more
  rounds, same-origin, robots-gated and still capped at N URLs. The default
  (`depth` 0) keeps the previous single-level behavior byte-identical.
- Opt-in WebMainBench-canonical markdown mode (`CRAWL_WMB_MD_MODE=official_h2t`,
  `[wmb]` extra): trafilatura's HTML output through html2text with links and
  images dropped, matching the benchmark's own scoring protocol. `no_links`
  runs the shipped renderer with links off. Unset by default, so the default
  renderer (links included) is byte-identical to the previous release.
  html2text is GPL-3.0-or-later: opt-in only, never bundled.
- Opt-in rs-trafilatura extraction (`[rs-steal]` extra,
  `CRAWL_RS_STEAL=1`): after our own extraction, rs's main content replaces
  ours when it keeps at least the rs page type's length ratio of our text
  (0.05 for documentation up to 0.40 for articles, 0.20 for unknown types);
  the switch is off by default and every failure falls back to our record.
  rs stubs are far shorter than a correct extraction, so the ratio gates on
  structure rather than an ML confidence score. Measured on WebContentExtraction
  dev halves: worst-half macro F1 +0.0474 (1,427 of 1,497 pages routed to rs).
- Type-gated catalog lane: on collection, listing, product, forum, and
  service pages, a structural chrome strip (nav, footer, breadcrumb and
  pagination rails, control forms, facet rails) followed by one
  re-extraction can replace the first extraction. Adoption is guarded: the
  re-extract must keep at least 45% of the original length and add few new
  words (addition-rate ceiling 0.10), which rejects vocabulary-inventing
  region swaps. Article and documentation pages are untouched. Measured on
  WebContentExtraction: sealed 511-page macro F1 0.8454 (baseline 0.8435).
- Layered configuration inspection: `--config`, `--print-config`,
  `--check-config` (crawl.toml fed inspection then; crawls read
  environment variables; runtime wiring is on the roadmap).
- Public roadmap, tag-gated PyPI trusted publishing, and `retry_on_error`
  enabled by default across the CLI, `crawl()`, and `crawl_frontier()`.
- CLI usage errors: an invalid URL scheme such as `file://` exits 2 with the
  fix in the message instead of a traceback; in a mixed batch an invalid URL
  becomes an error row and the rest still crawl.
- Opt-in posture for third-party recovery lanes: keenable.ai, Bing news
  snippets, and keyless Firecrawl now default to off. Enabling one sends the
  target URL to that service.

### Fixed

- An explicitly named `--config` file that does not exist is now a
  configuration error instead of a silent fall-through to defaults.
- A robots.txt with a malformed `Crawl-delay` no longer aborts frontier
  discovery; the bad value is ignored and valid delays are still honored.
- Site adapters reading JSON endpoints (KGL, PeerJ/PMC) no longer raise an
  uncaught `AttributeError` when the endpoint answers with a top-level JSON
  array; the row is skipped, not crashed.
- Stale docstrings corrected: the sitemap parser credit, the Firecrawl
  opt-in variable (consent flip), the first-party-JSON host count, a
  Greenhouse board that is not routed, and the removed render "fan".
- The default cache directory refuses symlinks and directories owned by
  another user (diskcache unpickles rows: a planted row is code execution).
  The event trail is written 0600 into a 0700 directory with O_NOFOLLOW.
- The source distribution ships `verify/` and `bench/` (the test suite
  imports them) and lists NOTICE, so the shipped tests can run from an
  sdist.
- The missing-browser hint no longer assumes `uv run`.
- Documentation corrections: real `page_type` values, archive label fields,
  the Firecrawl default port (3002), and a cron example that works (PATH,
  cache environment, one failed URL no longer kills the digest).

### Removed

- The silent `CRAWL_ARCHIVE` environment-variable alias; use
  `CRAWL_ARCHIVE_TODAY`.
- `CODE_OF_CONDUCT.md` (the stock Contributor Covenant, added in 0.1.0):
  no community process exists to enforce it, so it was boilerplate with no
  backing. SECURITY.md stays: private vulnerability reporting is real.
  Re-add it with a maintainer-signed enforcement section if a community
  actually forms.

## [0.1.0] - 2026-12-06

### Changed

- License: Apache-2.0 (was MIT). The runtime dependency tree carries no GPL,
  AGPL, or other strong-copyleft code: rnet (GPL-3.0) replaced by curl_cffi
  (MIT, same Chrome-131 fingerprinting), PyMuPDF (AGPL) replaced by pypdfium2
  (Apache-2.0/BSD-3-Clause) for PDF text and rendering, ultimate-sitemap-parser
  (GPL-3.0) replaced by a stdlib sitemap parser, platen-document removed
  because it hard-required PyMuPDF and the pdfium+tesseract OCR path measures
  better. pebble (LGPL-3.0) stays as an installed dependency and is never
  bundled; a licensing policy gate runs in CI.

### Added

- Distribution renamed to **slash-crawl** (the PyPI name `crawl` is taken);
  the import package and the CLI remain `crawl`.
- Licensing policy gate over installed dependency metadata plus built
  artifacts: permissive licenses ride as dependencies, LGPL never enters a
  built artifact, GPL/AGPL-class licenses fail runtime dependencies, dev-only
  packages (PyMuPDF as an AGPL test fixture builder) are pinned out of the
  runtime group.
- Repository hygiene gate over tracked files: no private paths, names, or
  internal codenames.
- SECURITY.md, CODE_OF_CONDUCT.md, issue and pull-request templates.
- Bounded sitemap/index/RSS/Atom document parser (stdlib), replacing the GPL
  sitemap dependency, with a decompression-bomb-bounded gzip reader.
- One-entry-point CLI (`crawl URL...`) with JSON-lines output and output modes
  (`full`, `content`, `structured`, `metadata`, `changes`, `digest`).
- Python API: `crawl()`, `crawl_many()`, `crawl_frontier()`.
- Fetch layer with a per-hop SSRF guard, response and decompression size caps,
  per-host rate limiting, hedged reads, and browser-grade TLS fingerprinting.
- Browser rendering for JavaScript-shell pages only, with a process-group
  owning launcher.
- Extraction: trafilatura plus an lxml floor, Markdown output, tables, links,
  images, iframes, citations, and SPA route-state mining before any render.
- PDF lane: two-engine fan with classifier-gated OCR fallback and typed
  empty-text errors.
- Archive recovery ladder: Wayback by default, archive.today and Common Crawl
  WARC opt-in, self-hosted FlareSolverr as a last resort; archived rows are
  labeled with their source.
- Disk cache with replay provenance: schema, expiry and content hash verified
  before replay; unchanged bodies replay the extraction itself.
- Change detection (`--mode changes`) and digest mode.
- Social-platform extraction lanes (GitHub, GitLab, Codeberg, Bluesky,
  Mastodon, Telegram, X, TikTok, Instagram).

[Unreleased]: https://github.com/rainisdeadlol/crawl/compare/v0.2.2...HEAD
[0.2.2]: https://github.com/rainisdeadlol/crawl/compare/v0.2.1...v0.2.2
[0.2.1]: https://github.com/rainisdeadlol/crawl/releases/tag/v0.2.1
[0.2.0]: https://github.com/rainisdeadlol/crawl/releases/tag/v0.2.0
[0.1.0]: https://github.com/rainisdeadlol/crawl/releases/tag/v0.1.0
