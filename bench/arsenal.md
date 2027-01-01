# Arsenal ledger: networking + concurrency + runtime

Date: 2026-12-16. Engine: the crawl checkout, Python 3.14.11, curl_cffi 0.17.0
(embedded libcurl 8.23.0-IMPERSONATE, BoringSSL, nghttp2 1.63.0, ngtcp2/nghttp3,
zstd 1.5.7, brotli 1.2.1), pebble 5.2.3, trafilatura 2.4.0, MAX_WORKERS=4,
MAX_TASKS_PER_WORKER=25.

Method: source reads (api.py, pipeline.py, adapters/http.py, pool.py) for the loop
story; local fixture server + curl_cffi for wire/codec/connection probes; LD_PRELOAD
A/B for allocators; `gh api` metadata + READMEs for engines. Stars deliberately
ignored. All numbers below were produced on this box by the bench scripts listed at
the end.

## Where asyncio actually runs (the loop-share story)

- Batch path: `crawl_many` (crawl/api.py:109). Two shapes:
  - in-process (shared_limiters given): `asyncio.gather` over N `crawl()` coros, all
    on ONE stdlib loop, extraction runs synchronously on that loop
  - pebble workers: `asyncio.wrap_future` per task (crawl/pool.py:150); each worker
    runs its own `asyncio.run` per submitted crawl (api.py:105)
- Fetch: `AsyncSession` = one curl_multi per session; all socket IO happens in C
  inside libcurl, the loop only dispatches callbacks (curl_cffi/aio.py)
- Extraction: `extract_port.extract(...)` is synchronous CPU on the loop
  (crawl/pipeline.py:1398) — trafilatura, ~171 ms median per LARGE page (measured,
  bench/arsenal_sprint_alloc.py extract probe)
- Loop internals in a warm medium crawl (cProfile, one run): asyncio base_events
  0.097 s + runners 0.068 s + events 0.033 s = ~0.20 s of 0.585 s profiled, but
  cProfile inflates call overhead; the honest A/B below is the number that counts
- A/B, 16 medium pages in-process gather (the frontier's path): **asyncio median
  1908.0 ms vs uvloop 1904.5 ms = -0.2% (noise)**

## Ledger rows

| # | repo | URL | license | lang | last commit | component | /crawl equivalent | benchmark (this machine) | integration cost | decision |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | MagicStack/uvloop | github.com/MagicStack/uvloop | MIT/Apache-2.0 | Python+C | v0.24.0 (2026-12-08) | event loop | `asyncio.run` at api.py:90 + `_crawl_one` | 16-page in-process batch: 1908.0 vs 1904.5 ms (-0.2%, noise). cProfile loop internals ~34% of profiled (inflated); true share ~0 | trivial (one import), but wrong place | **REJECT** |
| 2 | curl-impersonate / curl_cffi zstd | github.com/lwthiker/curl-impersonate | MIT | C+Python | curl 8.23.0-IMPERSONATE, 2026-10 | zstd/brotli decode | `adapters/http.py` `_read_capped` | native decode verified (hash match for gzip/br/zstd, bench/arsenal_sprint_zstd_native.py, 9/9 ALL_MATCH). Fixture ratios: zstd19 7.4% vs gzip9 8.2% (medium), 0.5% vs 1.1% (large). Decode: zstd 1.2-8.6 GB/s vs gzip 32-514 MB/s | none — chrome131 already advertises "gzip, deflate, br, zstd" on the wire (httpbin echo) | **REJECT** (already native; nothing to change without breaking browser parity) |
| 3 | curl-impersonate h2 multiplexing | (same) | MIT | C | same | HTTP/2 multiplexing | SessionPool (http.py:203), one session per in-flight fetch | 16 concurrent same-host fetches via 16 sessions = 16 TCP conns, 50.7 ms; one multiplexed session = 10 conns cold, 11-12 ms warm (bench/arsenal_sprint_h2*.py) | deliberate: two concurrent requests on one curl_cffi session lose per-request timeouts (measured, documented http.py:206-209) | **REJECT** (timeout correctness > connection reuse at the 8 req/s per-host limiter) |
| 4 | mimalloc | github.com/microsoft/mimalloc | MIT | C | 2.2.3-4.fc44 (dnf) | allocator | — (LD_PRELOAD=/usr/lib64/libmimalloc.so.2.2) | 60 LARGE extracts: 171.4 -> 183.1 ms median (+6.8% slower). Batch tree RSS peak 347.8 -> 348.9 MB (flat) | system package only, no code | **REJECT** |
| 5 | jemalloc | github.com/jemalloc/jemalloc | BSD | C | 5.3.0-14.fc44 (dnf) | allocator | — (LD_PRELOAD=/usr/lib64/libjemalloc.so.2) | 60 LARGE extracts: 171.4 -> 177.8 ms (+3.7% slower). Batch tree RSS peak 347.8 -> 366.4 MB, wall within noise (1742-2179 ms plain vs 1727-2030 jemalloc across 5 runs) | system package only, no code | **REJECT** |
| 6 | ProjectDiscovery/katana | github.com/ProjectDiscovery/katana | MIT | Go | 2026-12-14 (active) | crawling engine | crawl_frontier + discovery | vendor-run, warm-local; no /crawl-workload numbers possible (Go) | n/a (Go, license MIT but no direct reuse path) | **INVESTIGATE** |
| 7 | jaeles-project/gospider | github.com/jaeles-project/gospider | MIT | Go | 2024-04-21 (20 months stale) | spider | js_endpoints, archive adapters, limiters | vendor-run only | n/a | **REJECT** (stale; its JS link-gen and 3rd-party sources already have /crawl equivalents) |
| 8 | MontFerret/ferret | github.com/MontFerret/ferret | Apache-2.0 | Go | 2026-12-11 (active) | extraction DSL | ports + extractors | n/a | n/a | **INVESTIGATE** |
| 9 | spider-rs/spider | github.com/spider-rs/spider | MIT | Rust | 2026-12-13 (active) | crawler | crawl_many streaming results | vendor: 100k pages/3.9 s on M1 loopback (not transferable) | n/a | **REJECT** (streaming-consumer and JS-fallback-lane ideas already exist in /crawl) |

## Row notes

### 1. uvloop — REJECT (measured, not vibes)

The loop is not the bottleneck. Two independent numbers say it: the -0.2% batch A/B,
and the fact that in the pebble path each worker's loop is per-crawl anyway (no
cross-request contention), while in the in-process gather path extraction is
synchronous CPU on the loop — the loop waits, it doesn't burn. Prior campaign
(bench/asyncio-alternatives.md) reached the same verdict; this sprint re-confirmed
it on the current code with a fresh batch A/B. Cost of the change would be one
import; the measurement says it buys nothing.

### 2. zstd — no change needed; already native

`curl_cffi` 0.17.0 bundles libcurl 8.23.0-IMPERSONATE with `zstd/1.5.7` and
`brotli/1.2.1` compiled in. Chrome131 impersonation advertises
`Accept-Encoding: gzip, deflate, br, zstd` on the wire (verified via httpbin echo
through the same AsyncSession). A local server sending `Content-Encoding: zstd`
returns the hash-identical body through /crawl's client shape — native decode,
zero code. On the bench/perf.py fixture, zstd-19 is 0.6-0.8 points of encoded size
better than gzip-9 on medium/large pages (7.4% vs 8.2%; 0.5% vs 1.1%) and decodes
5-30x faster (1.2-8.6 GB/s vs 32-514 MB/s). But /crawl cannot choose the codec the
origin sends, and forcing a different Accept-Encoding order would break browser
parity — which is sacred here. Nothing to integrate; the finding is "already
covered". Note the huge fixture (2.75 MB) is 15 repeated prose sentences and its
near-zero ratios are not representative of real HTML.

### 3. h2 multiplexing inside curl_cffi — REJECT (by design)

Current code: SessionPool hands each in-flight fetch its own curl session; 16
concurrent same-host fetches => 16 TCP connections. One multiplexed session does
the same work warm in 11-12 ms (vs 50.7 ms cold pool) — but cold-start multiplexing
races connection establishment (10 conns on first batch). The pool exists because
two concurrent requests on one curl_cffi session lose their per-request timeouts
(measured upstream, documented in http.py:206-209); that timeout contract is what
keeps individual fetches bounded in a batch. /crawl's per-host limiter is 8 req/s,
so same-host parallel fetches are rare anyway, and the hedge path intentionally
spends a second connection per request to buy the measured p95 242 -> 103 ms
(http.py:50). Replacing the pool with multiplexed sessions would trade a hard
correctness property for a connection count nobody has measured as a bottleneck.

### 4/5. mimalloc / jemalloc — REJECT (measured)

Both install from dnf (mimalloc 2.2.3, jemalloc 5.3.0; mimalloc installed to
/usr/lib64/libmimalloc.so.2.2 for testing). The extraction batch is CPU-bound in
trafilatura/lxml, not allocator-bound: LD_PRELOAD of either makes the 60-page
extract probe 3.7-6.8% SLOWER, tree RSS peak flat (~348 MB plain vs ~349-366 MB
loaded), and batch wall time within run-to-run noise. Python's malloc arenas are
not the constraint. No venv or source impact; the decision is "do not ship".

### 6. katana — INVESTIGATE (ideas only, not code)

Stealable techniques, in order of /crawl value:
1. Layer-2 page-content-similarity filtering: after exact MD5 dedup, normalize away
   chrome (nav/header/footer/scripts) and cluster near-duplicates via simhash
   (Hamming distance 3) or tfidf/bm25 (score 0.85), with a per-cluster budget of
   fully-parsed pages. /crawl dedups exact bodies in the frontier seen-set only;
   template clones and parameterized listings (/users/123 vs /users/456) currently
   all get extracted.
2. URL-shape parameterization heuristic (`-filter-similar`, 10 distinct values
   before a path segment counts as a parameter) — cheap, independent of content.
3. Known-files crawling (robots.txt, sitemap.xml) at depth >= 3 — /crawl has
   SitemapDiscoveryPort, so this is partly covered.
4. Scope control (field/regex + exclude-by-cdn/private-ips/cidr/ip/regex) — /crawl
   has same-origin + SSRF guards; the "exclude" axis (CDN, private ranges) is the
   useful half.
5. Visit strategies (depth-first / breadth-first / priority) — /crawl frontier is
   FIFO.

Verdict: REIMPLEMENT only if the frontier's crawl budget ever rewards near-dup
skipping; start with items 1-2 as a bench experiment against scrape-evals, because
simhash filtering is ~20 lines of Python (hashlib blake2 + hamming on a 64-bit
fingerprint of the chrome-stripped body) and the risk is extraction coverage, not
transport.

### 7. gospider — REJECT

Stale (last commit 2024-04-21, 20 months). Its distinctive ideas — generate and
verify links from JS files (LinkFinder), URLs from Wayback/Common Crawl/
VirusTotal/AlienVault, per-domain concurrency, random UA — already have /crawl
equivalents (js_endpoints, archive adapters, host limiters, impersonation). Nothing
to integrate, nothing to steal that is missing.

### 8. ferret — INVESTIGATE (architecture, not transport)

A declarative extraction DSL (FQL) with an embeddable Go runtime. Techniques worth
recording for /crawl's adapter design:
1. Capability-based host values: the host decides exactly which objects/resources a
   program may touch — /crawl's ports enforce this informally; ferret makes it a
   first-class contract.
2. Compile-once/reuse plan: `Engine -> compile query -> create session -> run ->
   collect`. /crawl's CrawlRequest schema + port dispatch is the same idea with the
   query embedded in Python instead of a DSL.
3. Managed resource lifecycle (files/connections/cursors/streams closed with
   sessions) — /crawl's `resource_scope` already does this.
4. Bytecode VM + portable compiled programs for repeated execution — relevant only
   if extraction recipes ever become data-driven config.

Verdict: no integration path (Go, and the DSL model fights the ports-adapter
structure), but items 1 and 3 are worth encoding as invariants if the audit ever
grows beyond a single pipeline.

### 9. spider-rs — REJECT

Streaming result consumption (`subscribe` -> `rx.recv` as pages land) and a
smart-fallback ladder (proxy -> headless scrape -> markdown) are both already /crawl
shaped: `curl_cffi` `aiter_content` streams, and capdetect lanes + patchright
render already pick the cheap lane first. The 100k-pages/3.9s figure is an
M1-loopback vendor number and does not transfer to /crawl's network-bound,
fingerprint-sensitive workload.

## Environment notes (will not survive `uv sync`)

- venv additions during this sprint: `uvloop 0.24.0`, `hypercorn 0.18.0`
  (+ h2 4.4.1, hyperframe 6.1.0, priority 2.0.0, wsproto 1.3.2 — hypercorn's
  h2-capable local test server). Both wiped by `uv sync`.
- system packages (dnf, survive venv resets): `mimalloc 2.2.3-4.fc44`,
  `jemalloc 5.3.0-14.fc44`.
- wire behavior unchanged: no crawl/ source file was modified; the Accept-Encoding
  story (chrome131: "gzip, deflate, br, zstd") is untouched.

## Bench scripts + results (reproduce)

| script | result file | what it measures |
|---|---|---|
| bench/arsenal_sprint_loop.py | bench/results/loop_share.json | cProfile loop share; asyncio vs uvloop batch A/B |
| bench/arsenal_sprint_zstd.py | bench/results/zstd_fixture.json | gzip/br/zstd ratios + decode speed on perf fixtures |
| bench/arsenal_sprint_zstd_native.py | (stdout) | curl_cffi native zstd/brotli decode, hash-verified |
| bench/arsenal_sprint_h2.py | bench/results/h2_conns.json | TCP connection count, pool-of-sessions vs one multiplexed session |
| bench/arsenal_sprint_h2_reuse.py | bench/results/h2_reuse.json | warm-reuse batches on one multiplexed session |
| bench/arsenal_sprint_alloc.py | bench/results/alloc*.json | extractor timing + batch wall/RSS per allocator |
| bench/arsenal_sprint_alloc_tree.py | bench/results/alloc_tree*.json | aggregate process-tree RSS per allocator |

---

# Arsenal ledger — sprint A: HTML parsing + serialization + unicode

Date: 2026-12-16. Engine: the crawl checkout, Python 3.14.11, lxml 6.2.1
(libxml2 2.14.6), trafilatura 2.4.0. Fixture: `bench.perf.LARGE` (140,998 bytes,
900 `<p>` blocks, generated in-process by `_page("Large fixture", 900)`).
Method: GitHub API metadata (`gh api`) + PyPI JSON for repo state; source reads
of trafilatura 2.4.0's lxml imports and the vendored gumbo tree in
kovidgoyal/html5-parser; fresh micro-benchmarks on this machine
(`bench/arsenal_bench.py` + a py3.12 scratch venv). No `crawl/` source files
were modified; no push.

**Venv changes by this sprint (wiped by a later `uv sync`):** `uv pip install
--python ./.venv/bin/python selectolax==1.0.2 html5-parser==0.5.1
orjson==3.13.0 msgspec==0.23.0`. `html5-parser` is inert in this venv (import
raises RuntimeError: its vendored libxml2 2.12.10 != lxml's 2.14.6). A py3.12
scratch venv at `the scratch venv` (lxml 5.2.2, libxml2
2.12.6) carries the gumbo numbers below.

## Baseline that matters

`_strip_noise` (lol-html, 0.19 ms) + `trafilatura.bare_extraction` (35-38 ms over
two runs) on the 141KB fixture. Every parse engine measured costs 0.31-4.9 ms: trafilatura is
~60-120x a full DOM parse. A parser swap cannot move /crawl p95. trafilatura
2.4.0 imports `lxml.html`/`lxml.etree` in every module (core, htmlprocessing,
main_extractor, metadata, readability_lxml, justext_lite, baseline) and threads
`_Element`/`HtmlElement` through the whole extraction core, so a swap is a new
engine, not a flag. Only read-only side-scan integrations are viable.

## Verdict table

| repo | verdict | reason (one line) |
|---|---|---|
| trafilatura 2.4.0 (incumbent) | STAY | 37.9 ms of the 141KB pipeline; all competitor parses <= 0.8% of that |
| lexbor/lexbor + rushter/selectolax | INVESTIGATE | 2.1x faster parse (0.31 vs 0.64 ms) but parity for title+text side-scans; read-only use only |
| kovidgoyal/html5-parser 0.5.1 (gumbo fork) | REJECT | 4.2x slower than lxml in its own venv; hard import conflict with lxml 6.2.1 |
| google/gumbo-parser | REJECT | archived 2026-01-21 upstream; live code only inside the fork above |
| servo/html5ever | REJECT | no maintained Python binding (htmlpyever dead since 2017-03-04) |
| WebReflection/uhtml | REJECT | JS micro-render library, not an HTML parser |
| ijl/orjson | INTEGRATE | 10-20x faster on realistic records; byte-identical to compact utf-8 json |
| msgspec/msgspec | INVESTIGATE | same speed class; real win is Struct rewrite, not dict path |
| simdutf/simdutf | REJECT | no Python bindings on PyPI; decode already 14 GB/s vs 0.63 ms parse |
| cloudflare/lol-html (python-lolhtml 0.1.0) | KEEP (in-tree) | strip pass 0.19 ms; tokenizer scans with many Python callbacks are slower than lxml |
| untitaker/html5gum | REIMPLEMENT-if-ever | Rust WHATWG tokenizer, no Python binding; lol-html covers streaming rewrite |

## Ledger rows

| # | repo | URL | license | lang | last commit | component | /crawl equivalent | benchmark (this machine, 141KB fixture) | integration cost | dependencies introduced | decision |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | lexbor/lexbor | github.com/lexbor/lexbor | Apache-2.0 | C | 2026-12-10 (active) | HTML5 parser engine | lxml floor (`adapters/extract.py:624` `lxml_html.fromstring`), read-only side-scan | parse 0.306 vs lxml 0.644 ms (2.1x); side-scan title+text 0.739 vs 0.750 ms in the bench run, 0.818 vs 0.902 ms interleaved (parity to 1.1x faster); identical output: title 13 chars, body 134,614 chars | read-only only; cannot feed trafilatura | selectolax 1.0.2 (MIT binding, cp314 wheel) | **INVESTIGATE** |
| 2 | rushter/selectolax | github.com/rushter/selectolax | MIT (lexbor engine Apache-2.0) | Python+Cython | 2026-11-10 | Python binding to lexbor | same as row 1 | as row 1 | wheel only; no libxml2 conflict | selectolax 1.0.2 | **INVESTIGATE** (same decision as row 1) |
| 3 | kovidgoyal/html5-parser | github.com/kovidgoyal/html5-parser | Apache-2.0 | C (gumbo fork) | 2026-12-16 (0.5.1 released today) | HTML5 parser (vendored gumbo + libxml2 2.12.10) | lxml floor | 7.867 ms parse vs 1.86 ms lxml in py3.12 venv (4.2x slower); side-scan 8.419 vs 2.0 ms (4.2x); identical title/body output | hard runtime conflict: import raises when lxml bundles libxml2 2.14.x (py3.14 has no matching lxml wheel) | would require downgrading lxml to a 2.12-bundling wheel (none exists on py3.14) | **REJECT** |
| 4 | google/gumbo-parser | github.com/google/gumbo-parser | Apache-2.0 | C | 2026-01-21 (archived) | original gumbo parser | — | same engine as row 3 via the fork | archived upstream; no standalone Python binding | — | **REJECT** |
| 5 | servo/html5ever | github.com/servo/html5ever | MIT OR Apache-2.0 | Rust | 2026-12-16 (active) | WHATWG HTML5 parser (html5ever 0.40.1) | — | no maintained Python binding; htmlpyever last release 2017-03-04 | would need pyo3 wrapper from scratch | — | **REJECT** |
| 6 | WebReflection/uhtml | github.com/WebReflection/uhtml | MIT | JS | 2026-12-10 | client-side micro-render lib | — | not a parser; wrong category | — | — | **REJECT** |
| 7 | ijl/orjson | github.com/ijl/orjson | Apache-2.0 | Rust | 2026-10-07 | JSON serializer (dict->bytes) | `json.dumps(...).encode()` call sites (state.py:34, __main__.py:179/196, adapters) | small record 0.001 ms vs stdlib 0.015-0.017 ms (15x); large record 0.06 ms vs 0.88-1.46 ms (10-25x); byte-identical to `json.dumps(ensure_ascii=False, separators=(",",":"))` | drop-in where payload is str-keyed dicts; raises on non-str keys unless OPT_NON_STR_KEYS | orjson 3.13.0 (cp314 wheel) | **INTEGRATE** |
| 8 | msgspec/msgspec | github.com/msgspec/msgspec | BSD-3-Clause | Python+C | 2026-12-16 (active) | JSON serializer | same call sites | small 0.002 ms (8x); large 0.11 ms vs 0.88-1.46 ms (8-14x); same byte output as orjson | dict path adds nothing over orjson; real win needs Struct-typed records (record-type rewrite) | msgspec 0.23.0 | **INVESTIGATE** |
| 9 | simdutf/simdutf | github.com/simdutf/simdutf | Apache-2.0 | C++/Rust | 2026-12-16 (active) | UTF-8 validation/transcoding | `_decode` (extract.py:1062 `errors="replace"`) | decode strict 0.010 ms = 14.1 GB/s; lxml parse 0.633 ms; pre-validation adds ~1.6% for zero behavior change | no Python binding on PyPI (`simdutf`, `py-simdutf`, `isutf8`, `utf8-validator` all 404); pyo3 wrapper = REIMPLEMENT | — | **REJECT** |
| 10 | cloudflare/lol-html | github.com/cloudflare/lol-html | BSD-3-Clause | Rust | 2026-12-11 (active) | streaming HTML rewriter/tokenizer, no DOM | `_strip_noise` (`adapters/extract.py:876`) — already integrated | strip pass 0.19 ms (3.4x under lxml parse); tokenizer-only scan 1.23 ms with Python text callbacks (1.9x over lxml) | none — in-tree, python-lolhtml 0.1.0 | python-lolhtml 0.1.0 | **KEEP** (no change) |
| 11 | untitaker/html5gum | github.com/untitaker/html5gum | MIT | Rust | 2026-12-01 (active) | WHATWG tokenizer without DOM construction | discard-scan primitive | no Python binding (PyPI 404); numbers not possible | pyo3 wrapper from scratch | — | **REIMPLEMENT-if-ever** |

## Row notes

### 1/2. lexbor + selectolax — INVESTIGATE (read-only side-scan only)

Real advantage is parse-only (0.306 vs 0.644 ms, 2.1x). Once you extract title
and body text — which is what a side-scan gate would do — the totals are
0.739 vs 0.750 ms: parity. Output is identical on the fixture (title 13 chars,
body 134,614 chars). Use case if ever justified: a discard gate (title/text
length, `p` count) before spending trafilatura budget, or a cheap quality
fingerprint for cache hit decisions. It cannot replace the lxml floor because
trafilatura needs lxml trees (see baseline above). selectolax 1.0.2 installs as
a cp314 manylinux wheel bundling lexbor statically; no libxml2 entanglement, so
it coexists with lxml harmlessly.

### 3/4. html5-parser (gumbo fork) — REJECT (measured + import-hard-killed)

Source-read findings: (a) kovidgoyal/html5-parser vendors gumbo and libxml2
2.12.10 inside the built extension; its `__init__.py` requires the running
lxml's libxml2 to share MAJOR.MINOR and raises `RuntimeError` otherwise.
Installed in the py3.14 venv (lxml 6.2.1 / libxml2 2.14.6), the import fails
with that exact error — no workaround short of downgrading lxml, and no lxml
wheel bundling 2.12.x exists for py3.14. (b) google/gumbo-parser itself is
archived (2026-01-21); its code only continues inside the fork above. (c)
Performance: in the py3.12 scratch venv where it does import, gumbo's parse is
7.87 ms vs 1.86 ms for that venv's lxml (4.2x slower), and a title+text
side-scan is 8.42 vs 2.0 ms. Output is identical (title 13 chars, body 134,614
chars) — so there is no quality excuse for the cost. html5-parser's own README
claims >30x over pure-Python html5lib; the relevant comparison for /crawl is
lxml/libxml2, and it loses.

### 5. html5ever — REJECT

No maintained Python binding: htmlpyever's last release is 2017-03-04. Building
a pyo3 wrapper around html5ever (Rust, requires cargo + vendored dependencies)
is REIMPLEMENT territory for a project that must stay lxml-bound anyway.

### 6. uhtml — REJECT

webreflection/uhtml is a client-side micro-render library (JS). The only other
"uhtml" is Plan 9's charset preprocessor (uhtml.c in the mothra browser).
Neither is an HTML parser; PyPI has no uhtml package.

### 7. orjson — INTEGRATE

Byte-level differences (verified directly, all else byte-identical):
- `json.dumps(ensure_ascii=False, separators=(",",":"))` output is
  **byte-identical** to `orjson.dumps` and `msgspec.json.encode` on the test
  record (str keys, nested lists/dicts, non-ASCII).
- stdlib default escapes non-ASCII: 4,722 vs 2,233 bytes (2.1x) on the small
  record; 165,004 vs 150,336 on the ~150KB one.
- NaN/Infinity: stdlib emits bare `NaN`/`Infinity` (invalid JSON); orjson and
  msgspec emit `null`. A float that became NaN in extraction would change value.
- orjson 3.13.0 raises `TypeError` on ints > 64-bit (`10**20`); stdlib and
  msgspec pass them through. trafilatura fields are str/int/float/list/dict only,
  so this is theoretical.
- Float formatting (`0.1`, `1e-17`, `1.0000000000000002`), large ints, `\x7f`
  and U+2028/U+2029 escaping, and `<`/`>`/`&` handling are identical across
  all three (this orjson version does not escape `<>&` by default; the old
  `OPT_NO_ESCAPES` option no longer exists).
- Key order (insertion order) preserved by all.

Speed on realistic records (this machine): small (2.2KB output) 0.001 ms vs
0.015-0.017 ms stdlib (15x); ~150KB record 0.06 ms orjson / 0.11 ms msgspec
vs 0.88-1.46 ms stdlib (10-25x, varies with load).

### 8. msgspec — INVESTIGATE

Same output bytes and same speed class as orjson. Its differentiator is
`Struct`-typed encode (faster still, validates schema), but that is a
record-type rewrite of ExtractRecord/CrawlResult, not a call-site swap. If the
orjson swap (row 7) lands, msgspec adds nothing on the dict path.

### 9. simdutf — REJECT

No Python bindings on PyPI (all name variants 404). Even ignoring that: strict
UTF-8 decode is 0.010 ms (14.1 GB/s) vs 0.633 ms for the lxml parse itself;
a separate validation pass before lxml would add ~1.6% cost and change no
failure mode, because libxml2 already normalizes/reports invalid sequences
itself (bogus `\xff` byte: lxml parses; strict decode raises UnicodeDecodeError
at offset 18). /crawl already decodes once with `errors="replace"` before
trafilatura sees a str. Validating bytes twice for zero behavior change is the
opposite of the discipline this pipeline has elsewhere.

### 10. lol-html — KEEP (already integrated)

`_strip_noise` (adapters/extract.py:876) is the streaming strip primitive and
the fastest DOM-free pass measured: 0.19 ms (3.4x under a full lxml parse).
Tokenizer-only scans with per-text-chunk Python callbacks are 1.23 ms — slower
than lxml's 0.64 ms parse because callback density, not the tokenizer, is the
bottleneck. Implication: discard scans should use sparse selectors (script,
style, svg, p-count) and never count every text node.

### 11. html5gum — REIMPLEMENT-if-ever

WHATWG-compliant tokenizer without DOM construction (untitaker), MIT, active.
No Python binding exists (PyPI 404), and the existing lol-html integration
already covers the streaming-rewrite/discard-scan niche. Only worth a pyo3
wrapper if a future campaign needs WHATWG tokenizer fidelity without a DOM —
not now.

## Bench scripts + results

| script | what it measures |
|---|---|
| bench/arsenal_bench.py (main venv) | parse speed (lxml/lexbor/std-lib html.parser/lol-html), title+text side-scans, JSON dict->bytes timing + byte diffs, UTF-8 decode vs parse |
| `the scratch venv/bin/python` (py3.12 + lxml 5.2.2) | html5-parser/gumbo parse + side-scan, lxml/lexbor parity on the same venv |

Numbers are fresh per-invocation medians (50 runs, 5 warmup) on this box; absolute
times move with load, ratios do not. Only `bench/arsenal.md` (this file),
`bench/arsenal_bench.py`, and scratch files under `the scratch dir `
were created.

---

## Sprint D: micro-sweep — the overheads nobody profiles

Date: 2026-12-16. Same env as sprint B (Python 3.14.11, trafilatura 2.4.0,
MAX_WORKERS=4). Method: direct median timings of the smallest units
(`bench/arsenal_micro_d.py`), one instrumented live crawl for per-record call
counts (`bench/arsenal_micro_d2.py`, wraps `is_challenge`/`_looks_like_js_shell`/
`_parse` with counters, no crawl/ edits), one cProfile of a single warm crawl
(cold profile = 0.364s, warm = 0.208s; trafilatura's own import-time work
pollutes the cold one, so the ranking below uses the warm run), and a scratch
install (`a scratch target dir`, NOT the venv) for the GitHub
candidates. Results: `bench/results/arsenal_micro_d.json`,
`arsenal_micro_d_followup.json`. All numbers are medians on the 141KB LARGE
fixture unless stated.

## Ledger rows

| # | repo | URL | license | lang | last commit | component | /crawl equivalent | benchmark (this machine) | integration cost | decision |
|---|---|---|---|---|---|---|---|---|---|---|
| 12 | python-hyper/rfc3986 | github.com/python-hyper/rfc3986 | NOASSERTION | Python | 2026-12-07 (active) | URL parse+normalize | `_internal/url.py` normalize() = 10.8µs/URL, percent-encoding + dot-segment + scheme/host case folding included | rfc3986 parse-only 6.9µs but its normalize does NOT do what /crawl needs: it leaves `EXAMPLE.com` unlowered, leaves `%2F` unescaped, and does not resolve `./..` segments (verified: parse+unsplit 14.6µs, and the output diverges from in-tree on all four axes) | would have to re-implement the missing axes on top, slower | **REJECT** |
| 13 | niksite/url-normalize | github.com/niksite/url-normalize | MIT | Python | 2026-11-19 (active) | URL normalize | same | 6-URL batch: 327µs vs 49.9µs in-tree = 6.6x slower | none | **REJECT** |
| 14 | jkehler/python-urltools | github.com/jkehler/python-urltools | MIT | Python | 2015-03-25 (stale) | URL normalize | same | not run (11-year-stale, PyPI 0 stars) | n/a | **REJECT** (stale) |
| 15 | saghul/pycares | github.com/saghul/pycares | MIT | C+Python | 2026-12-14 (active) | c-ares resolver | `net._lookup()` = getaddrinfo | getaddrinfo warm 417µs; pycares channel warm 72µs (5.8x). BUT the TTL cache already collapses misses to once per host per 5min, hit path is 0.33µs, and the SSRF guard must resolve exactly what the fetch layer would resolve (rebinding-after-TTL-expiry tests depend on real resolver semantics) | sync guard + async resolver, and a resolution-semantics fork is a security-relevant divergence | **REJECT** |
| 16 | aio-libs/aiodns | github.com/aio-libs/aiodns | MIT | Python | 2026-12-14 (active) | async resolver over pycares | same | same story as row 15 (72µs/query); adds an event-loop dependency the sync guard doesn't have | n/a | **REJECT** |
| 17 | Vizonex/cyares | github.com/Vizonex/cyares | MIT | Rust | 2026-12-14 (active) | pycares successor | same | same resolver math, 7 stars | n/a | **REJECT** |

## micro-sweep findings

Ranked by measured per-record cost (warm single LARGE crawl, 0.208s total;
"share" = share of the whole record).

| # | finding | measured | where | fix | GitHub faster impl? |
|---|---|---|---|---|---|
| 1 | `_prose_texts` (structured_blocks sentence tokenization) | **17.2ms tottime / 30.4ms cum** (3 calls/record) | `crawl/_internal/structured_blocks.py:184` | it is crawl's own Python; the `text_len_c`-style C-accel pattern already proven in trafilatura_patches applies | no external equivalent; in-tree C-accel |
| 2 | `is_challenge` is called **12x per record** (the recovery ladder re-checks `_needs_recovery` 9x, each calling `is_challenge`, plus 3 direct calls), and each call re-decodes + re-lowers the entire body and re-scans all 20 markers | **13.4ms/record = 6.4% of crawl** (12 calls, 13.355ms instrumented; the marker-scan genexpr alone shows 12.67ms tottime in profile) | `pipeline.py` ladder (`_fetch_with_recovery`), `flaresolverr.py:72` | compute the lowercased body once per record, pass it down; or memoize the verdict keyed on `body[:N]` hash | none needed — no library is the fix, memoization is. A C-accel is possible but the 13ms is already inside a network-bound ladder |
| 3 | `link_density_c` wrapper overhead: the C helper is invoked per-element through trafilatura's loop | **11.6ms tottime over 3600 calls** (3.2µs/call wrapper) | `crawl/_internal/link_density_accel.py:36` (via `trafilatura_patches.link_density_test`) | accept, or batch link-density decisions in C over the whole tree | the C core is already the fast path; no GitHub swap |
| 4 | `re.findall` scans on page text | **8.2ms over 5 calls** (~1.6ms/call) | large-text regex scans (built-in method, unattributed in profile) | profiled; largest single-call regex scans | none measured |
| 5 | `render_markdown` re-runs `_extraction_html` on the raw html that `_trafilatura_surface_body` already stripped | **VERIFIED 2 calls/record with the same 140,981-byte input**; 0.28µs on 141KB pages but **126ms on XBRL-class pages** (4.7MB: 62.9ms per strip call) | `adapters/extract.py:1016` + `:1057` (render_markdown re-imports it) | thread the already-stripped html into `render_markdown` | in-tree plumbing, no library involved |
| 6 | `render_markdown`'s second `trafilatura.extract` | 43.3ms/record | `adapters/markdown.py` | KNOWN cost, accepted: byte-identity contract (Round 9 merge revert) | no |
| 7 | 13 lxml `document_fromstring` parses per record + 5414 `text_content()` calls | 5.5ms + 7.4ms | `extract.py` surfaces + trafilatura internals | the known parse-reuse fix (15 parses down to 2.7ms, measured 2026-12-16) | lxml is already the C floor |
| 8 | 10,248 `str.lower()` calls (0.25µs each) | 2.6ms | dominated by `is_challenge` decode-lower + `js_shell` | covered by finding 2's memoization | no |

Stage-by-stage answers (measured, not vibes):

- **(1) CLI arg processing + config loading — exonerated.** `argparse.parse_args` 145µs and `appconfig.load()` 150µs (no `crawl.toml`) / 201µs (with file) are both once-per-invocation costs, not per-call. Env flag reads are 0.86µs each (~6/record, ~5µs total). Nothing is re-read per crawl call. No /crawl source change; no GitHub swap.
- **(2) URL normalization + validation — exonerated, and GitHub loses.** `normalize()` 10.8µs/URL; every regex is module-level (grep-verified, no per-call compile). rfc3986 cannot express /crawl's normalization axes (dot-segments, `%2F` unescaping, host case-fold all diverge — verified), url-normalize is 6.6x slower in the same batch. The in-tree implementation is already the fastest thing measured.
- **(3) DNS TTL cache — exonerated.** Hit path 0.33µs/call (dict get + monotonic + tuple copy; removing the `list(addresses)` copy buys 0.065µs). Miss = 417µs real getaddrinfo, but one miss per host per 300s TTL. pycares/aiodns/cyares would be 5.8x faster per miss but add async-in-sync-resolver complexity and fork resolver semantics the rebinding tests rely on. The cache was the right fix and it is already in place.
- **(4) robots/ETag/archive side paths — exonerated.** robots gate 1.9µs per URL (`discovery.allowed`); robots fetch is once per host per TTL; ETag `head()` only fires on the cache-hit path with validators present; `is_public_url` (line 1022) runs only on the 404 branch and costs 455µs there (it defaults to `resolve=True` — acceptable on an error path, but worth knowing).
- **(5) attr-lookup/function-call overhead in hot loops — the real cost is call COUNT, not call price.** Per-call overhead is cheap (port construct 0.15µs, `dataclasses.replace` 2.9µs, env chain 3µs); the damage is `is_challenge` x12 (finding 2) and the 3600-element `link_density_c` loop (finding 3).
- **(6) logging in hot paths — clean.** Grep: 9 `logger.warning` sites in all of `crawl/`, every one on an error/except path; zero in the hot loop. Disabled logging costs 0.2µs (isEnabledFor fast path) with a NullHandler; 8.4µs only if nothing is configured (lastResort writes to stderr) — and no hot path hits it.
- **(7) double `_extraction_html` — verified, cost is page-size dependent.** Confirmed: 2 calls/record, both fed the full original html. 0.28µs total on 141KB pages (noise), but on XBRL filings the 4.5MB strip regex runs twice for 126ms of pure waste. The second `trafilatura.extract` in `render_markdown` (43.3ms) is the known, contract-bound cost.
- **(8) cProfile top-20 non-trafilatura-core** (warm, 0.208s): `_prose_texts` 17.18ms tot (30.40 cum, 3 calls) · flaresolverr `<genexpr>` 12.67ms (252 calls) · `link_density_c` 11.62ms (3600 calls) · re.findall 8.22ms (5) · str.join 7.42ms (7319) · lxml text_content 7.38ms (5414) · lxml document_fromstring 5.52ms (13 parses!) · str.split 5.39ms · lxml lookup 5.68ms cum · str.lower 2.60ms (10248) · re.search 2.47ms (4552) · htmldate idiosyncrasies_search 2.39ms · len 1.76ms · dict.get 1.72ms · `_make_block` 1.68ms tot / 9.93 cum (904 calls) · structured_blocks genexpr 1.67ms (8100) · collapse_ascii 1.62ms · `_detect_main_region_c` 1.41ms · `_chrome_elements` 1.39ms · any 1.31ms (1802). The trafilatura core itself is 0.07s tottime / ~0.14s cum of the 0.208s record — the rest is crawl's own Python and stdlib.

## Bench scripts + results (sprint D)

| script | what it measures |
|---|---|
| bench/arsenal_micro_d.py | per-stage micro-medians: argparse/config, normalize, dns hit/miss, attr-lookup + dispatch, is_challenge/js_shell/challenge scans, _extraction_html call count, warm single-crawl cProfile |
| bench/arsenal_micro_d2.py | instrumented live crawl: per-record call counts + times for is_challenge/_looks_like_js_shell/_parse, trafilatura share, fast-path numbers |
| bench/arsenal_micro_d3.py | GitHub candidates benchmarked against in-tree (rfc3986, url-normalize, aiodns; deps in `a scratch target dir`, venv untouched) |
| bench/results/arsenal_micro_d.json, arsenal_micro_d_followup.json | raw outputs |

---

## Extraction ecosystem survey (2026-12-16)

The rock: text pass 242 ms + markdown pass 107 ms on the 141 KB fixture (round-9
numbers). Three questions: (1) one-pass text+markdown, (2) faster extraction
cores, (3) faster compare/xmltotxt pieces. Scripts: `bench/arsenal_c.py`
(one-pass PoC), `bench/arsenal_c_chars.py`, `bench/arsenal_c_design.py`,
`bench/arsenal_c_design2.py`, `bench/arsenal_c_ecosystem.py`,
`bench/arsenal_c_pieces.py`; results in `bench/results/arsenal-c-ecosystem.json`.

### C1. One-pass text+markdown: NOT viable (byte-identical bar)

`trafilatura.extract()` exposes NO Document: `_internal_extraction()`
(core.py:678) calls `bare_extraction()` (core.py:741), serializes via
`determine_returnstring()` (core.py:764) and returns `document.text` only.
`extract()` IS `bare_extraction()` + serialization, same engine, same pipeline.
The Document is capturable mid-flight (monkeypatch `_internal_extraction` or
`bare_extraction`, or just call `bare_extraction(as_dict=False)` directly, which
crawl already does for the text pass) — so the DESIGN is sound, the OPTION SETS
are the blocker, not the API.

Root cause of the round-9 merge failure, corrected. The note in
`adapters/extract.py` blamed "the compare/dedup machinery rewrites link hrefs to
'#'". Verified wrong: grep of all of `trafilatura/*.py` finds NO '#' rewrite of
hrefs/targets anywhere (the only `'#'` hits are XPath/comments). `readability_lxml.py`
has no href handling at all. The real mechanism, measured:

`include_links` changes the TREE, not just serialization:

- links=False (text pass): `convert_tags` rewrites `<a>` to `<ref>` WITHOUT
  target; `prune_unwanted_sections` then `strip_tags(tree, "span", "ref")` —
  refs are gone before serialization, so text is plain.
- links=True (markdown pass): refs keep `target`; they survive into the body
  and `xmltotxt` renders them as `[text](url)` markdown even in txt format.

Same for comments: include_comments=True vs False changes pruning decisions, so
the trees diverge in CONTENT, not only in markup. Measured on 24 real WCXB
pages (0001-0024) with the option sets matched to each pass:

| variant | tree options | text IDENT | md IDENT | time (24 pages) |
|---|---|---|---|---|
| A baseline (2 passes, crawl today) | links=F/c=T + links=T/c=F | 24/24 | 24/24 | 1620 ms |
| B links=False tree | links=F, comments=T | 24/24 | **0/24** | 929 ms (1.74x) |
| C links=True tree | links=T, comments=F | **1/24** | 24/24 | 661 ms (**2.45x**) |
| C + refs unwrapped post-hoc | links=T | 1/24 | 24/24 | n/a |
| C + refs removed post-hoc (itertext merge) | links=T | 6/24 | 24/24 | n/a |

Divergences beyond link markup: whitespace (`here .` vs `here.`, `\xa0` vs
space), and real content diffs (link-density pruning deletes different blocks
with/without refs: e.g. "Stop editing. Start clicking" block survives the
links=True tree but is dropped in crawl's text). So no single tree reproduces
both contracts byte-identically. **The one-pass design is NOT viable at the
byte-identical bar.** What it WOULD buy: 2.45x on the extraction pair (661 vs
1620 ms over 24 pages) at the cost of a changed text contract.

### C2. Extraction ecosystem survey (141 KB fixture + 60-page WCXB sample)

| candidate | license | latest | 141KB ms | speedx | WCXB F1 (60p sample) | with% | decision |
|---|---|---|---|---|---|---|---|
| trafilatura 2.4.0 (incumbent) | Apache-2.0 | 2026-11-23 | 36.9 | 1.00x | 0.9308 | 86.6% | STAY (champion on this sample) |
| rs-trafilatura 0.1.1 (Rust port) | MIT/Apache-2.0 | 2026-04-04 | 21.0 | 1.76x | 0.9087 | 80.7% | REJECT (fidelity: -2.2pt F1, -6pt with-snippet; no newer version exists, 0.1.1 IS latest) |
| trafilatura-rs 0.1.12 (drop-in Rust) | MIT/Apache-2.0 | 2026-12 | 39.2 | 0.98x | byte-identical text on fixture | 100% | REJECT (same speed, no win; also only reproduces 1.11.0/2.3.1 semantics per cycle) |
| boilerpy3 1.0.7 | Apache-2.0 | 2023-11-01 | 32.5 | 1.14x | 0.8274 | 61.4% | REJECT (worse fidelity) |
| readability-lxml 0.9 | Apache-2.0 | 2026-08-27 | 43.6 | 0.85x | 0.8609 | 75.9% | REJECT |
| justext 5.1.0 | BSD-2 | 2026-12-09 | 43.3 | 0.85x | 0.8480 | 73.7% | REJECT |
| extractous 0.3.0 (Rust) | Apache-2.0 | 2024-12-21 | 59.2 | 0.62x | 0.8010 | 85.3% | REJECT (slower + worse) |
| goose3 3.1.22 | Apache-2.0 | 2026-07-23 | 313 | 0.12x | 0.7990 | 67.8% | REJECT |
| readabilipy 0.3.0 (JS engine) | MIT | 2024-12-02 | 1378 | 0.03x | 0.9138 | 85.8% | REJECT (node.js child per call) |

crawl's own output on the same 60-page sample scored identically to trafilatura
2.4.0: F1 0.9308 (93.1%), precision 0.9434, recall 0.9361. The best competing
core measured is readabilipy 0.3.0 at 0.9138 (91.4%), a Readability.js port
that spawns a Node.js child per call; the best native Python core is
readability-lxml at 0.8609 (86.1%). Raw numbers:
`bench/results/arsenal-c-ecosystem.json`.

Venv installs made for this survey: `extractous`, `readability`, `readabilipy`,
`stringzilla`, `rapidfuzz`, `cydifflib`, `trafilatura-rs` (all recorded in the
cycle above; `readability` 0.3.2 was uninstalled because it collides with
readability-lxml's module name). No newer rs-trafilatura exists (PyPI checked,
0.1.1 is latest) — the 0.8591 vs 0.8719 gap has NOT closed.

### C3. compare_extraction / xmltotxt pieces

- `compare_extraction` (external.py:83) is NOT a substring-diff compare. It
  decides between the custom and readability tree by LENGTH comparisons
  (`_prefer_readability`: `len_text > 2*len_algo` etc.) plus an XPath
  cleanliness check and justext rescue. No SequenceMatcher, no string diffing.
- crawl's `_diff_fields` (pipeline.py:1124) is a dict `!=` comparison — no
  substring diff there either.
- `xmltotxt` (pure Python, xml.py:896): **4.0 ms** on the extracted body
  (135,513 chars) = **9% of the 43 ms second pass**. Faster equivalents all
  fail byte-identity: lxml `tostring(method="text")` is 73x faster but drops
  the `\n` separators between block elements (verified: py != tostring(text)).
  lxml `.itertext()` is 6.6x faster, also diverges (no newline merge).
- substring `in` is already C-speed (0.001 ms for 2 probes on 135K chars);
  stringzilla (SIMD) is pointless. `difflib.SequenceMatcher` is 681 ms on a
  half-vs-half 67K-char compare — pathologically slow, and crawl does not use
  it anywhere (grep clean). CyDifflib was SLOWER (2.8 s) than stdlib difflib
  here (autojunk/cython mismatch); rejected.
- Decision: xmltotxt stays (9% of the second pass, cannot be replaced
  byte-identically). compare_extraction stays (it's length checks, nothing to
  accelerate). No substring-diff acceleration is load-bearing anywhere in the
  current pipeline.

### Sprint C verdict table

| item | verdict | evidence |
|---|---|---|
| one-pass text+markdown (byte-identical) | NOT VIABLE | 24-page differential: md-only from links=True tree (1/24 text), text-only from links=False tree (0/24 md); trees diverge in content via link-density pruning |
| one-pass at a changed text contract | VIABLE, REJECT for now | 2.45x (661 vs 1620 ms/24 pages); changes text output, violates the byte-identity contract the round-9 merge was reverted for |
| extract() exposing Document | no (returns text only); bare_extraction(as_dict=False) returns the Document | core.py:512-584, 678-765 |
| round-9 note's href-'#' root cause | WRONG (corrected) | grep: no '#' rewrite anywhere in trafilatura 2.4.0 |
| trafilatura-rs newer versions | none (0.1.1 latest) | PyPI checked 2026-12-16 |
| alternative extraction cores | all rejected | see table C2 (fidelity -2 to -10pt F1, no speed win above boilerpy3) |
| faster xmltotxt | not byte-identically possible | 73x faster but drops \n; stays at 4 ms (9% of pass) |
| faster substring-diff compare | not load-bearing | compare_extraction is length-based; _diff_fields is dict != |

---

## War-room targets (2026-12-16)

Fresh ranking (`.venv/bin/python bench/warroom.py discover --pages 8 --top 15`,
`bench/results/profile-20261216-223035.json`, 926.2 ms / 8 pages, sha
6cda366282ea) put four non-core items on the list: `document_fromstring`
47.93 ms / 66 calls, `extract_catstags` 34.21 ms / 15 calls,
`re.Pattern.search` 20.62 ms / 22,019 calls, `copy.py:62:copy` 20.49 ms /
217 calls, `_compiler.py:39:_compile` 13.38 ms / 2,450 calls. Each was
instrumented with a runtime-only spy (`bench/arsenal_sprint_e.py`, monkeypatches
only, corpus: 8 WCXB pages, one process, results in
`bench/results/sprint-e-{re,copy,parse,catstags}.json`). `crawl/` untouched.

### Ledger rows

| # | target | component | /crawl equivalent | benchmark (this machine) | integration cost | decision |
|---|---|---|---|---|---|---|
| E1 | re-compiler audit: `_compiler._compile` 13.38 ms / 2,450 calls; loop: 2,417 runtime compiles / 3 crawls | trafilatura + lxml EXSLT `re:test()` | the crawl's patched prune (trafilatura_patches.py:71) | 213 top-level compiles / 8 crawls in 31.6 ms; 201 are one-time import constants; recurring runtime compiles ≈12 / 8 crawls ≈ 1.6 ms | precompile 4 constants: ≤0.1 ms / 8 crawls | **MEASURED, NOT WORTH ACTING ON** |
| E1b | `re.Pattern.search` 20.62 ms / 22,019 calls | lxml EXSLT `re:test()` XPath callbacks (Python's re per element) | the crawl's patched prune evaluates OVERALL_DISCARD_XPATH | 20.62 ms / 8 crawls, ~2,750 element-tests / crawl | port upstream f3beff8e (#1237) attribute checks into the crawl patch | **PORT TARGET** (see E1) |
| E2 | `copy.copy` 20.49 ms / 217 calls (+ deepcopy) | trafilatura core/_prepare_tree, compare_extraction, xmltotxt, htmldate find_date | the two trafilatura passes | 405 copy/deepcopy calls / 35.4 ms over 8 crawls (~4.4 ms/crawl); two full-tree copies at 685 µs + 610 µs | fork trafilatura internals (~200 lines) | **INHERENT — fails drift bar** |
| E3 | `extract_catstags` 34.21 ms / 15 calls | trafilatura metadata | the metadata pass inside bare_extraction | 32.63 ms / 8 crawls; regex 0.21 ms (0.6%), XPath + block_text 32.42 ms (99.4%) | precompile regexpr: ~0.06 ms | **INHERENT — no faster upstream (master byte-identical)** |
| E4 | `document_fromstring` 47.93 ms / 66 calls | lxml parse | the trafilatura + crawl boundary parses | 66 calls / 45.33 ms / 8 crawls (8.25/crawl, 5.67 ms/crawl) | the only hoistable site (crawl `_parse`) already hoisted in 6ac7cdf | **INHERENT — nothing left to hoist** |

### Sprint E findings

**E1 — the re-compiler audit: the loop's number is a miscount; the real
regex cost is `re:test()` XPath callbacks, and upstream already fixed it.**

What `_compiler.py:39:_compile` actually counts. That function is the internal
per-subpattern emitter (one call per alternation branch), not a pattern
compile. Controlled experiment: 213 top-level compiles produce 2,450
`_compile` node emissions (~11.5 per pattern). The loop's "2,417 runtime re
compiles per 3 crawls" is the same miscount, plus import-time constants
labeled as runtime.

Spy (8 crawls, one process): 358 str-pattern passes → 213 compiles in 31.6 ms.
- 201 compiles are one-time import constants (trafilatura xpaths/constant/
  filters/utils, courlan, configparser, `_strptime`). Persistent workers pay
  these once per 25-task lifetime, amortized to ~8/crawl.
- Recurring runtime compiles: ≈12 / 8 crawls, all cache-hit after first. Sites:

| file:line | pattern | passes | compiles |
|---|---|---|---|
| trafilatura/metadata.py:500 (extract_catstags) | `/tag(?:y|ies|s)?/`, `/categor(?:y|ies|s)?/` | 53 each | 1 each |
| trafilatura/utils.py:667-668 (language_code) | `[\s,;]+`, `[-_]` | 8 each | 1 each |
| trafilatura_patches.py:71 (OVERALL_DISCARD re:test) | `^shar\|social\|viral\|newsletter\|syndication\|tags\|sidebar\|banner\|br...` | 2 | 2 (0.86 ms) |

Precompile fix list (the exact answer to "which sites pass string
patterns"): 4 module-level constants, `_RE_TAG_HREF`/`_RE_CATEGORY_HREF` in
metadata.py, `_RE_LANG_PARTS`/`_RE_LANG_DASH` in utils.py. Total saving ≤0.1 ms
per 8 crawls. Not worth acting on.

The real regex cost is `re.Pattern.search` (20.62 ms / 22,019 calls): per-
element EXSLT `re:test()` XPath callbacks. lxml's re:test delegates to Python's
re, so every element with @id/@class in a pruned tree triggers one Python
search. The crawl's patched prune evaluates OVERALL_DISCARD_XPATH (the
`^shar|social|viral|...` vocabulary from xpaths.py:210-211) per page.

GitHub faster-implementation check: upstream commit f3beff8e (PR #1237, merged
2026-12-15, i.e. AFTER trafilatura 2.4.0's 2026-11-23 release) replaced the
overall-discard `re:test()` rules with Python attribute checks
(`_discard_boilerplate`/`_discard_hidden` in xpaths.py), keeping the same
rules. Master still carries 38 `re:test` occurrences (RAW_TREE_PRUNE etc.), so
the upstream fix is partial. Port design: the crawl's trafilatura_patches
prune override already owns the OVERALL_DISCARD evaluation; replacing the XPath
expression evaluation there with the same attribute checks removes the
20.62 ms class. Stage: design ready, no crawl-side change written yet.

**E2 — copy.copy: inherent. The two big copies protect trees that
tree_cleaning and readability mutate in place.**

Spy (8 crawls): 405 copy/deepcopy calls, 35.4 ms.

| site | calls | ms | per-call | verdict |
|---|---|---|---|---|
| trafilatura/core.py:148 `_prepare_tree` copy(tree) | 16 | 10.96 | 685 µs | INHERENT (tree_cleaning mutates; raw tree survives for compare_extraction; master unchanged) |
| trafilatura/external.py:96 compare_extraction copy(tree) | 16 | 9.76 | 610 µs | INHERENT (readability/justext mutate; master unchanged) |
| trafilatura/xml.py:904 xmltotxt deepcopy | 64 | 4.15 | 65 µs | caller-preservation contract |
| trafilatura/main_extractor.py:786 extract_content deepcopy | 16 | 3.33 | 208 µs | pruning mutates |
| trafilatura/core.py:894 find_date deepcopy | 6 | 3.17 | 528 µs | htmldate's contract (deepcopies trees passed in) |
| trafilatura/metadata.py:455 extract_author deepcopy | 3 | 2.50 | 832 µs | AUTHOR_DISCARD pruning mutates |
| baseline.py:309 block_text copy | 177 | 0.59 | 3.3 µs | cheap |
| main_extractor handle_code_blocks / handle_titles deepcopy | 61 / 38 | 0.44 / 0.32 | ~7-8 µs | cheap |

A full-tree copy (685 µs) is cheaper than a re-parse (~1.7 ms), and round 9
proved the alternative (sharing the tree between extract and markdown)
diverges 25/25 pages. Upstream master still has both 600+ µs copies. Fixing
this requires forking `_extract`/`compare_extraction`, ~200 lines for ~20 ms
per crawl. Fails the drift bar; the loop's "284/crawl (~24 ms)" is the full
pipeline (all surfaces) where my spy covers the trafilatura surface only.
Verdict: inherent, no action.

**E3 — extract_catstags: the regex is 0.6% of the cost; the XPath pass is
99.4%. Not C-able, not worth precompiling, not skippable.**

Spy: 32.63 ms / 8 crawls, of which `re.search` is 0.21 ms. The regexpr is
rebuilt per call (`"/" + metatype.rstrip("y") + "(?:y|ies|s)?/"` at
metadata.py:500) but that costs one cache lookup, not a compile. The real
cost is XPath evaluation over CATEGORIES_XPATHS/TAGS_XPATHS (9 expressions per
call) plus `block_text` per candidate, both already C (lxml). The Python
remainder is a thin loop; a C port buys nothing measurable. Categories/tags
are kept fields (not in `_NON_FIELDS`), so the pass is load-bearing. Upstream
master `extract_catstags` is byte-identical to 2.4.0 — no faster implementation
to loot. Verdict: inherent, ~2.3 ms/crawl, no action.

**E4 — document_fromstring: every remaining site is inherent; the only
hoistable one was already hoisted.**

Map (spy, 8 crawls): 66 calls / 45.33 ms = 8.25/crawl, 5.67 ms/crawl.

| site | calls | ms | classification |
|---|---|---|---|
| utils.py:424 `load_html` ← core.py:403 bare_extraction | 16 (2/crawl) | 26.93 | INHERENT: trafilatura's own parse; tree is mutated (round 9: sharing the Document diverged 25/25). load_html returns an already-parsed tree unchanged (utils.py:404), so a pre-parsed tree would skip the parse — but trafilatura mutates it, so the caller keeps a private copy; that was the rejected round-9 design. |
| extract.py:1074 `_parse` (crawl boundary) | 8 (1/crawl) | 14.65 | ALREADY HOISTED: 6ac7cdf made one parse serve title + tables. Inherent now. |
| utils.py:351 `fromstring_bytes` ← external.py:39 compare_extraction | 16 (2/crawl) | 3.10 | INHERENT: readability summary parse |
| readability_lxml.py:140 get_article | 16 (2/crawl) | 0.40 | INHERENT, negligible |
| readability_lxml.py:236/242 transform_misused_divs | 10 | 0.25 | INHERENT, negligible |

Classification: hoistable: none remaining. deepcopy-able (parse-once + copy):
none — trafilatura mutates its tree. Inherent: all. GitHub check: lxml's
`document_fromstring` is the canonical C parse entry point; no faster
implementation exists, and trafilatura's `load_html` is unchanged in master.

### Verdict table

| target | measured | finding | action |
|---|---|---|---|
| re compiles | 213/8 crawls, 31.6 ms; runtime recurring ≈1.6 ms | loop's 2,417/3 crawls = `_compile` node emissions + import-time constants; 3 runtime sites, all cache-hit | precompile 4 constants, ≤0.1 ms — skip |
| `re.Pattern.search` | 20.62 ms / 22,019 calls | lxml EXSLT `re:test()` callbacks; upstream f3beff8e (#1237) replaced the rules with Python attribute checks | **port into the crawl's trafilatura patch — the only real re win on the table** |
| copy | 405 calls / 35.4 ms | two full-tree copies inherent (tree_cleaning/readability mutate); master unchanged | none — drift bar |
| extract_catstags | 34.21 ms / 15 calls | regex 0.6%, XPath + block_text 99.4%; upstream byte-identical | none — inherent |
| document_fromstring | 47.93 ms / 66 calls | all inherent; the hoistable site already hoisted in 6ac7cdf | none — inherent |

Overall verdict on the four runtime targets: three are inherent
(chain: trafilatura's mutation contract makes the copies and the extra
parses structural, and its XPath-based discard makes the per-element
`re:test()` searches the cost). One actionable item exists: the
`re.Pattern.search` 20.62 ms class, with a known upstream fix (f3beff8e,
#1237) and a crawl-side port path (the trafilatura_patches prune override
already owns the OVERALL_DISCARD evaluation). The precompile fix list from the
loop's brief is real but sub-0.1 ms: the only sites passing string patterns at
runtime are extract_catstags, language_code, and the OVERALL_DISCARD
vocabulary, and all of them are cache-hits after first compile.

## Bench scripts + results (sprint E)

| script | result file | what it measures |
|---|---|---|
| `bench/arsenal_sprint_e.py` | `bench/results/sprint-e-re.json` | re: str-pattern passes, actual compiles, per-site caller attribution (`re` spy) |
| same | `bench/results/sprint-e-copy.json` | copy/deepcopy calls, sites, per-call cost (`copy` spy) |
| same | `bench/results/sprint-e-parse.json` | document_fromstring call sites with 4-level caller chains (`parse` spy) |
| same | `bench/results/sprint-e-catstags.json` | extract_catstags split: regex vs XPath + block_text (`catstags` spy) |

## Sprint F: the architectural step-change survey (2026-12-16, Phase 7)

Question: is a step change (not incremental ms) available anywhere in the
extraction surface? Five candidates: (1) streaming extraction during parse,
(2) zero-copy decompress->parse chains, (3) one pass yielding both text and
markdown byte-identically, (4) adaptive parsers per type/size, (5) AOT
runtimes (Rust/Go/GraalVM/nativeimage/mypyc/cython). Sources: repo
source-reads + GitHub metadata, the academic literature cited per row, and
fresh local probes on this box (`bench/results/arsenal_f.json`, scripts at the
end). `crawl/` source untouched; tree clean apart from the two untracked bench
artifacts this sprint created.

### Ledger rows

| # | repo / paper | URL | license | lang | state | component | /crawl equivalent | benchmark (this machine) | integration cost | decision |
|---|---|---|---|---|---|---|---|---|---|---|
| 18 | kohlschutter/boilerpipe (Google Code archive + mirror) | github.com/kohlschutter/boilerpipe | Apache-2.0 | Java | archived (2011 archive; mirror stale) | SAX boilerplate removal: HTMLDocumentHandler is a SAX ContentHandler, text blocks classified as events arrive, no tree (release note 2010-05-06: "supports TagSoup and other HTML balancers through a SAX ContentHandler") | content_region + the whole extraction core | no Python binding (JVM); 2024 14-extractor study: Boilerpipe mean F1 0.834 vs Trafilatura 0.883; the 2018 follow-up (Viveros-Jiménez) rebuilt it ON the HTML tree for fidelity | full reimplementation in Java, fidelity below trafilatura | **REJECT** |
| 19 | GeneralNewsExtractor/GeneralNewsExtractor (GNE) | github.com/GeneralNewsExtractor/GeneralNewsExtractor | MIT | Python | active | readability-style scoring extractor | trafilatura bare core | DOM-bound (needs a tree), same algorithm class as trafilatura; sprint C already rejected every DOM-bound alternative on fidelity (-2 to -10 pt F1) | swap = fidelity loss | **REJECT** |
| 20 | miso-belica/justext | github.com/miso-belica/justext | BSD-2 | Python | active | paragraph preselection | trafilatura's fallback rescue | already vendored in-tree as trafilatura's justext_lite; the rescue role is load-bearing (trafilatura bundles it for exactly this) | none | **KEEP** (already integrated; sprint A row 11 stands) |
| 21 | oracle/graalpython | github.com/oracle/graalpython | UPL / GFTC | Java+Python | 25.3 (Python 3.13.14) | AOT standalone runtime with cpyext | the whole extraction surface | not measured here; GraalPy's own docs: "when many C extensions are involved, performance can vary a lot"; lxml must be built from source | would fork the venv for an unmeasured experiment | **REJECT** |
| 22 | mypy/mypyc | github.com/mypyc-dev/mypyc | MIT | Python->C | active | AOT compiler | trafilatura's surface | mypyc docs' own ceiling: 40% of time outside compiled code => at most 2.5x overall even at 100x on the compiled part; real-world case (glyph.im, annotated library) ~85%; here the hot surface is lxml-call-bound, so 1.1-1.3x on the pass | trafilatura is unannotated; annotation effort is a week+ for sub-ms-class returns | **REJECT** |
| 23 | cython/cython | github.com/cython/cython | Apache-2.0 | Python->C | active | AOT compiler | same | same story as 22 plus .pyx rewrites; the campaign's proven mechanism is the direct .c port and it is already applied everywhere a whole operation moved to C | .pyx rewrite of upstream code | **REJECT** |
| 24 | rs-trafilatura / trafilatura-rs / extractous (Rust ports) | measured in sprint C | MIT/Apache-2.0 | Rust | rs-trafilatura 0.1.1 is the latest (no newer exists; trafilatura-rs only reproduces older semantics) | trafilatura core in Rust | trafilatura bare core | rs-trafilatura 1.76x speed, WCXB 0.8591 vs our 0.8719; trafilatura-rs 0.98x byte-identical text; extractous 0.62x slower + worse | fidelity or no win | **REJECT** (fidelity wall, measured twice) |
| 25 | servo/html5ever | github.com/servo/html5ever | MIT/Apache-2.0 | Rust | active | WHATWG parser | parse layer | has no incremental/streaming mode (Servo docs); no maintained Python binding (sprint A) | n/a | **REJECT** |
| 26 | untitaker/html5gum | github.com/untitaker/html5gum | MIT | Rust | active | tokenizer without DOM construction | the lol-html niche | sprint A verdict stands: no Python binding; the streaming-tokenizer-with-Python-callbacks measurement (1.23 ms vs 0.64 ms lxml parse) already killed the idea of a Python-callback gate | pyo3 wrapper from scratch | **KEEP (sprint A verdict stands)** |
| 27 | pyoxidizer/pyoxidizer | github.com/indygreg/pyoxidizer | MPL-2.0 | Rust+Python | 0.26 line | frozen interpreter binary | cold CLI (575 ms: 375 import + ~50-80 startup + fetch + extract) | their benchmarks: in-memory imports 1.15-1.19x over filesystem imports on a 506-module stdlib import; `python -S` 1.78x over `python -c 1` startup | an artifact of the dev machine; the hot path is a long-running process where imports are paid once | **EXPERIMENT (cold path only)** |
| 28 | Oracle GraalVM native-image (Java) | graalvm.org | GFTC | Java | active | native-image AOT | the Java-side content extractor | = a native boilerpipe reimplementation; fidelity below trafilatura | full reimplementation | **REJECT** |
| 29 | google/incremental-dom | github.com/google/incremental-dom | MIT | JS | active | virtual-DOM patching library, NOT an HTML parser | — | wrong category (row is a guard against confusion) | — | **REJECT** |
| 30 | Beyond a Single Extractor (arXiv 2602.19548) | arxiv.org/html/2602.19548 | paper | n/a | Feb 2026 | multi-extractor union per page class; extractor choice matters per content type (resiliparse beats trafilatura by ~10 pp on WikiTQ tables; +71% token yield from the union) | the adaptive-parser idea | the field's direction is classifier-then-extract, not one extractor everywhere | evidence for a page-class router; requires per-class validation on real pages | **INVESTIGATE** (idea only) |
| 31 | Diffbot Extract (classify-then-extract) + ScrapingBee per-site configs | diffbot.com/products/extract; scrapingbee.com | commercial | service | active | classify the page into a page type, then extract per schema; per-site rule configs (Turboparser lineage) | the recovery ladder + the custom-vs-readability choice in compare_extraction | n/a (service) | service-side model; not a library | **INVESTIGATE** (the stealable idea is the router, not the product) |
| 32 | Index-based Web Content Extraction (arXiv 2512.06641) | arxiv.org/abs/2512.06641 | paper | n/a | 2025 | re-framing LLM extraction latency via pre-indexing | trafilatura core | LLM-extraction cost is seconds-to-minutes class, not ms; not a latency play for this pipeline | n/a | **REJECT** (research fiction here) |
| 33 | libxml2 incremental push parser + custom input callback | xmlCreatePushParserCtxt / xmlParserInputBuffer | libxml2 (MIT) | C | in-tree in lxml | inflate stream feeding the parser directly | the fetch + parse boundary | measured bound below: the "intermediate buffer" does not exist in Python (the bytes object is the parse input); ceiling ~100 us on compressed inputs | would fork the input path for every consumer (second pass, recovery lanes, raw_html floor) | **REJECT** |

### Item notes

**1. Streaming extraction — the parse is 1.8% of the problem.**
Fresh on the 141 KB fixture: lxml parse 605 us, pass1 33.4 ms, pass2 33.0 ms.
Even a hypothetical streaming extractor that eliminated the parse entirely
buys 1.8%. The real cost is per-node work inside the tree, which is
post-parse. The literature's one streaming artifact is Boilerpipe (Java,
SAX ContentHandler, no tree), and its 2018 follow-up moved it to the HTML
tree for fidelity — the direction was toward trees, not away. Incremental
C parsers exist (libxml2 SAX + xmlPushParser, lexbor SAX) but they emit
events; they do not extract main content, and html5ever/parse5 have no
streaming mode. Python-callback tokenizer gates are slower than the parse
(sprint A: 1.23 vs 0.64 ms). The lol-html strip (0.19 ms) is the one
streaming win and it is in-tree. There is no known streaming formulation of
trafilatura's pruning: subtree text densities, link densities that differ
per option set (round 9), repeated-region comparisons between siblings,
ancestor-aware scoring. A streaming trafilatura = a new algorithm with
unmeasured WCXB fidelity.

**2. Zero-copy decompression — no buffer to remove.**
curl_cffi decodes natively in C inside libcurl (sprint B: hash-verified
zstd/brotli/gzip through the same AsyncSession; chrome131 advertises them).
The fetch delivers a bytes object; lxml parses it directly; no Python-side
intermediate copy exists. Measured: gzip decompress of the 141 KB fixture
103.8 us; the bytes object is never copied (0.2 us identity path); parse
605 us. A true zero-copy chain (inflate feeding xmlCreatePushParserCtxt via
a read callback) removes at most the decompress+bytes-build, ~100 us on
compressed inputs = 0.1 ms of a 33 ms pass, and only for pages that arrive
compressed. libxml2 has no zstd. No C implementation of zstd->libxml2
zero-copy exists that crawl could use, and the fetch side already owns
decode. It would also fork the input path for every consumer.

**3. One pass, two outputs — measured impossible, twice, and the fork buys nothing.**
The option sets are the divergence, not the compare stage:
- compare_extraction (external.py) is length comparisons plus an XPath
  cleanliness check (sprint C3). A C port of "the whole compare stage"
  buys <1 ms.
- links=True keeps refs through convert_tags and prune; refs inflate link
  densities, so different blocks get deleted (sprint C: links=True tree
  gives the text contract on 1/24 real pages; links=False tree gives the
  markdown contract on 0/24; post-hoc ref surgery tops out at 6/24).
  include_comments changes pruning too. Round 9's 25/25 real-page
  divergence is the same tree-level root cause.
- Shareable work between the passes, measured: the lxml parse (605 us; a
  deepcopy alternative is 225 us, so a fork sharing one parse saves at most
  ~0.4 ms) and crawl's XBRL strip `_extraction_html` (0 for normal pages;
  11-17 ms on synthetic XBRL-class pages; 62.9 ms/call on a real SEC filing
  per sprint D). The strip is called once per pass (adapters/markdown.py:46),
  so threading the already-stripped html into render_markdown saves one
  strip pass: 0 on normal pages, 11-63 ms on XBRL-class pages. That is
  crawl-side plumbing, no fork, no trafilatura drift; idempotency needs a
  real-page differential before it ships.
- xmltotxt (4 ms of pass 2) stays: lxml's totext drops the \n separators
  and itertext drops newline merging (sprint C3).

Verdict: no fork, no C port of the compare stage. Contract renegotiation
(one tree, markdown from it) buys 2.45x on the pair (661 vs 1620 ms/24
pages) but changes the text bytes; campaign rule 2 keeps it rejected.

**4. Adaptive parsers — precedent exists, and it is mostly in-tree already.**
Diffbot classifies the page into one of its page types before extracting.
The 2026 Apple/Stanford paper shows the field's direction: per-page-class
extractor choice (resiliparse for tables/code, trafilatura for prose), union
of extractors for yield. In-tree: trafilatura's own compare stage (custom vs
readability tree, justext rescue), crawl's route-data miners, content-type
dispatch, the thin-page gate, the recovery ladder, CRAWL_NO_MARKDOWN.
Per-SIZE dispatch has almost no precedent worth stealing (the round-11
knob matrix measured no size-based knob that wins without page divergence;
the 500 KB XBRL strip gate is the only one). The stealable idea is the
page-class router; the fidelity bar means it needs per-class validation on
real pages, and it improves robustness, not latency. Not a step change.

**5. Rust/Go/GraalVM/AOT — the core is either fidelity-bound or glue-bound.**
Rust ports were measured this campaign: rs-trafilatura 1.76x speed at
0.8591 vs 0.8719 fidelity; trafilatura-rs 0.98x byte-identical; extractous
0.62x. The fidelity wall is closed. In-language AOT (mypyc/cython) applies
to the Python glue only, and the hot surface is lxml-call-bound (3,770+
text_content calls/page, the hot stages are C-calls and str ops per rounds
4 and 8): mypyc's own docs cap it ("if you spend 40% of time outside
compiled code, even if compiled code would go 100x faster, overall
performance will only be 2.5x faster"), the best real-world mypyc case
(glyph.im, annotated pure-Python library) is ~85%, so here the realistic
ceiling is 1.1-1.3x on the 33 ms pass. PyPy's FAQ: CPython extensions are
"often much slower than in CPython due to the need to emulate refcounting"
— trafilatura's per-node lxml crossings are the worst case for cpyext.
GraalPy: AOT standalone binary exists but C extensions must be built from
source and its own docs warn that performance varies a lot with many C
extensions; Python 3.13 only. Go has no port with trafilatura fidelity in
the ecosystem. The only real AOT win is cold-start: PyOxidizer-style
in-memory imports 1.15-1.19x over filesystem imports, `python -S` 1.78x over
`python -c 1` startup — the 375 ms import chain could plausibly become
~250-350 ms in a frozen binary, but that is a cold-CLI artifact, not
the extraction surface. CPython 3.14's experimental JIT (PEP 744, already
on this box) is micro-benchmark-grade in its public numbers.

---

## Step-change assessment (the verdict per item)

| # | candidate | verdict | what is available today | what is research fiction | realistic ceiling |
|---|---|---|---|---|---|
| 1 | streaming extraction (extract during parse, no DOM) | **REJECT** | lol-html strip 0.19 ms (in-tree); libxml2/lexbor SAX event parsers in C | trafilatura-fidelity extraction during a SAX pass; Boilerpipe is the only SAX precedent (Java, different algorithm class, mean F1 0.834 vs trafilatura 0.883) | the parse is 605 us of a 33 ms pass = 1.8%; a perfect streaming extractor saves 1.8% |
| 2 | zero-copy decompress->parse | **REJECT** | curl_cffi native decode (already C, hash-verified) | anything to remove: no intermediate buffer exists in the Python layer | ~100 us on compressed inputs = 0.3% of a pass |
| 3 | one pass -> both contracts byte-identical (fork trafilatura / C port of compare) | **REJECT (fork + port)** | strip threading: 0 ms normal pages, 11-17 ms synthetic / 62.9 ms real per call on XBRL-class pages; sub-ms otherwise | a single tree reproducing both contracts (measured 0/24, 1/24, max 6/24 on real pages) | sub-ms without the strip; <=63 ms with it, XBRL-class only; contract renegotiation buys 2.45x on the pair (rejected for now: changes the output contract) |
| 4 | adaptive parsers per type/size | **INVESTIGATE (router only)** | in-tree classification already: route-data miners, content-type dispatch, thin-page gate, recovery ladder, CRAWL_NO_MARKDOWN, trafilatura's compare stage + justext rescue | a size-based dispatch that wins (the round-11 knob matrix found none) | robustness, not latency |
| 5 | Rust/Go/GraalVM/nativeimage/mypyc/cython | **REJECT** | the .c accelerator precedent (collapse 11.4x) already applied everywhere a whole operation moved to C | AOT-ing the trafilatura core: Rust ports hit the fidelity wall (0.8591 vs 0.8719), mypyc/cython hit the glue-bound ceiling (1.1-1.3x), GraalPy/PyPy cpyext is a bet in the wrong direction | cold CLI ~250-350 ms via a frozen binary (cold-path artifact, imports are paid once in the hot path) |

**Overall verdict: no step change is available on the extraction surface.**
The remaining floor is structural: the trafilatura core is option-set-bound
(the two contracts need two trees) and everything around it is per-node lxml
work that C ports have already taken as far as they go. The honest levers
left are (a) upstream (trafilatura exposing a one-pass API that emits both
contracts), (b) the output-contract call (2.45x on the pair, text bytes
change), (c) the XBRL strip threading (11-63 ms, SEC-filing class only), and
(d) a frozen binary for the cold CLI. Everything else in this survey is
either measured-no-win or blocked by the byte-identity bar.

## Bench scripts + results (sprint F)

| script | result file | what it measures |
|---|---|---|
| `the scratch dir sprint_f_probes.py` | `bench/results/arsenal_f.json` | lxml parse vs tree deepcopy (shareable parse), pass1/pass2 bare_extraction timings, gzip decompress vs bytes copy (zero-copy bound) |
| `the scratch dir sprint_f_probes2.py`, `sprint_f_probes3.py` | same | crawl's XBRL `_extraction_html` strip cost: no-op on normal pages; 11-17 ms synthetic XBRL-class at 500-6000 hidden blocks |

## Correction (sprint E): the re-cache commit's compile count was a miscount

a5ac75c's rationale cited 2,449 cache-miss compiles per 3 dev-page crawls.
Sprint E's spy proved re._compiler._compile is the per-subpattern internal
emitter, not a compile: the real count is 213 compiles per 8 crawls (201
one-time import constants, recurring runtime compiles ~12/8 crawls, ~1.6 ms).
The 4096-entry cache stays (pure sizing, no behavior change, battery green),
but the dev-workload win claim is WITHDRAWN - the compiles were never a
per-crawl cost. The real regex cost is elsewhere: per-element EXSLT
re:test() XPath callbacks, 20.62 ms/8 crawls (22,019 re.Pattern.search
calls), addressed by the f3beff8e port below.

## PR investigation (the user's list + the sweeps, 2026-12-17)

| PR | Verdict | Reason (measured) |
|---|---|---|
| trafilatura #1232 (merged 2026-12-15) | ADOPT - port queued | REAL fidelity bug in our 2.4.0: the tree-cleaning undo restores scripts/styles; the probe (/tmp/pr1232_probe.py, run on the installed 2.4.0) leaks window.checkout JSON (276 chars) into the output on swallowed-shop pages, with AND without crawl's patches. The upstream fix: 7 lines (ALWAYS_CLEANED stripped before the undo snapshot). |
| trafilatura #1237 (merged 2026-12-15) | ADOPTED already (e366b68) | lane G's normalized diff vs upstream master: _first_of identical, _discard_boilerplate identical (only the alias naming differs); the token vocabulary sourced from the installed xpaths module so a drift fails the shape check. The 38 remaining re:test on master are in OTHER expressions (not the discard path). |
| crawl4ai #2700 (sitemap TTL cache) | already in tree | crawl's sitemap fetch flows through the response cache (the TTL machinery in cache.py); TTL-only hits already skip the re-request. |
| crawl4ai #2699 (lazy UA data) | N/A | crawl ships no user-agent list data file; nothing to lazy-load. |
| crawl4ai #2711 (the link bonus cap) | N/A | crawl has no link-relevance scoring (the discovery adapter does not rank); nothing to cap. |
| crawl4ai #2718 (WARC export) | WATCH | a new output feature (the archive format), not performance; not built unless asked. |
| curl_cffi #737 (TCP fingerprint) | REJECT | CLOSED upstream, never merged: the tcp_fp option does not exist in curl_cffi. |
| curl_cffi #888 (streamed reads, merged) | REJECT | crawl reads the full body by contract (the extraction needs all of it); MAX_DECOMPRESSED_BYTES already caps the memory. The streaming would only help a use case crawl does not have. |

Note: the first investigation attempt (the first investigation batch) died on the model provider (the 30,000 s stall); its verified partials are incorporated here (the port-vs-upstream diff from lane G's transcript, the probe result from lane G's script, the sweep + the #888 find from lane H's transcript).

## The cold-start lever: measured dead in both shippable forms (2026-12-17)

F estimated the frozen binary at ~250-350 ms of import savings. Measured:
- PyInstaller onefile: 1,748 ms cold vs 304 ms venv CLI (5.7x SLOWER -
  every launch extracts the 98 MB archive). Dead.
- python -S with explicit venv paths: 397 -> 381 ms on the FULL import
  chain (-16 ms, marginal). The earlier 266 -> 117 ms figure measured
  only `import crawl` and benefited from crawl's lazy trafilatura
  import; the real cold CLI loads the whole chain either way. Dead.
- Remaining theory (PyOxidizer-style in-memory imports): the project is
  abandoned upstream; the onedir form saves only the archive extraction
  that onefile pays, not the interpreter boot.

Verdict: the ~375 ms import chain is trafilatura's own module tree and
the interpreter boot; no available packaging form removes it. The cold
CLI's 575 ms stands as the floor for a fresh process. The artifacts
(dist/, build/, the spec) were deleted after the measurement.

## The dedup audit (what runs more than once, 2026-12-17)

The fresh call-count profile over 8 real pages found the record flow's
duplications, each assessed:

| Duplicate | Cost | Verdict |
|---|---|---|
| The second extraction (the markdown pass's extract() re-runs parse + clean + prune + extract + compare) | 34.7 ms/crawl cum | INHERENT, proven the third independent way: the two contracts need different trees (the text strips the refs the markdown needs; the link densities differ; the prune decisions differ). Round 9 proved sharing diverges 25/25; F's survey re-proved it; this audit confirmed the call-tree structure shares nothing safely. |
| extract_metadata x2 (the text's bare + the markdown's extract both compute it) | 15.4 ms/crawl in the second copy | DEAD after the honest attempt: the id(tree) memo is vacuous (the two passes hold different tree objects - caught in review before shipping), with_metadata=False diverges 24/24 page/mode combinations (the metadata header IS part of the markdown bytes), and a content-hash key is unsound (the metadata reads the body fallbacks that differ between the trees). |
| compare_extraction / readability.summary x2 | 16.6 ms/crawl | INHERENT (the different trees per pass). |
| load_html (the parse) x2 | ~2.6 ms/crawl | INHERENT (each pass mutates its tree; sharing was round 9). |
| is_challenge, _extraction_html, the title/tables parse | already deduped (the memo, the strip threading, the parse hoist) | shipped earlier in the campaign. |

The one-pass-both-contracts idea is now proven dead on three independent
attempts spanning a week. The record flow's duplication is the price of
the two output contracts' byte-identity.

## The multi-call speedup lens: closed with a spy (2026-12-17)

The dedup audit asked whether the things called many times can be made
faster. The full accounting:

| Multi-called thing | Calls | Status |
|---|---|---|
| link_density predicate | 4,535/8 crawls | already C (the shipped accelerator) |
| per-element re:test() callbacks | 22,019/8 crawls | killed by the f3beff8e port (20.6 ms) |
| text_content per-element calls | 3,770+/page | lxml C already; the Python-call tax is the round-7 wall |
| collapse / content_region / text_len | per element | already C |
| re.search | 106/8 crawls, ALL metadata.py:500 (extract_catstags' per-href check) | measured ~0.5 ms/8 crawls with a runtime spy - the earlier 12 ms estimate counted the re._cache fast path, not real work. NEGLIGIBLE. |

Verdict: there is no remaining multi-called Python surface worth more
than a millisecond per crawl. The big multi-call costs are C-owned or
killed; the rest is sub-millisecond. The lens is closed with a
measurement, not an assumption.

## The author/date vocabulary cache: built, tested, rejected at 0.02 ms/crawl (2026-12-17)

The falsification of the "no multi-call target" claim found the author/date
vocabularies as the biggest remaining compiled-regex cluster (12,969 + 4,338
searches per 8 crawls). Tested anyway: the prototype
(the per-call attribute-tuple cache over the four _author_* functions,
scratch wcxb-first-1212/author_cache_proto.py) measured:

- identity: 4 functions x 8 real pages, 0 divergences (the cache is correct)
- the 4 functions on 8 pages: upstream 45.63 -> cached 45.44 ms = 0.19 ms
  saved = 0.02 ms/crawl

The tuple-key construction and dict lookups cost nearly what the 1 us
short-string regex searches cost. The cache is correct and pointless. The
earlier estimate (net <1.5 ms/crawl) was optimistic; the measured net is
zero. Closed: do not rebuild without a cheaper key.

## The 2026-12-17 batch: wreq, HTTPCloak, http-tls, readex, rust-trafilatura

| Candidate | Verdict | Evidence level | Reason |
|---|---|---|---|
| wreq (0x676e67, Rust, 1155 stars, active) | REJECT | inspected | a Rust HTTP client; crawl is Python, and the browser fingerprint capability is already the curl_cffi incumbent. The bridge (subprocess/PyO3) for a network-bound layer buys nothing measurable. Its JA3 shape was already noted in the wreq row above. |
| HTTPCloak (sardanioss, Go, 1414 stars, MIT) | REJECT | inspected | the same story in Go: fingerprint-identical HTTP exists in the incumbent; the language adds a boundary. |
| http-tls (PyPI 1.4.6, MIT, the Rust + BoringSSL stack) | REJECT, steal noted | ran | installed and fetched example.com (200, 577 bytes, 0.19 s): a working Python client with JA3/JA4/HTTP2/QUIC. But the HTTP layer's share is network-bound (the loop-alternatives math), both clients impersonate Chrome, and swapping the stack for a fingerprint parity would re-certify everything for no measured gain. ONE idea worth watching: its QUIC/HTTP3 support, which curl_cffi lacks; revisit if HTTP/3 becomes the standard for target sites. |
| readex (0x4D44, Rust, 2 stars) | REJECT | inspected | readability-class extraction ports; crawl's own competitor table already measured that class at 86.1% vs our 93.1%. |
| rust-trafilatura (markusmobius, 3 stars) | REJECT | inspected | the rs-trafilatura family's fidelity gap is measured (0.8591 vs 0.8719 on WCXB); a 3-star independent port does not change it. |

Theme verdict: none of the five beat what the project already has. The fetch-layer
candidates are fingerprint-capability duplicates in other languages; the extractors
sit in the algorithm classes we already out-measure.

## wreq vs curl_cffi: the measured side-by-side (2026-12-17, correcting the batch row)

Same URL (tls.peet.ws/api/all), same machine, 5 runs each:
- fetch: wreq 268 ms median vs curl_cffi 422 ms = 1.57x FASTER for wreq.
- JA4 prefix identical (t13d1516h2_8daaf6152771): the same TLS shape; the
  suffixes differ only by Chrome version (149 vs 131).
- HTTP/2 Akamai hash IDENTICAL (52d84b11737d980aef856699f885ca86).
- The user-agent: wreq Chrome/149, curl_cffi Chrome/131.

So wreq's quality is at least equal (newer Chrome) and its speed is
better at the HTTP layer. The verdict stands as REJECT for crawl only on
the integration boundary (Rust into a Python process needs a bridge; the
IPC overhead against a fetch that is a fraction of end-to-end time), NOT
on "no measured gain" - that reason was wrong. Steal-worthy idea: the
next time the HTTP layer's client overhead matters (a high-request-rate
deployment), wreq is the measured-faster candidate.

## The three-way HTTP client comparison (2026-12-17): the same URL, the same machine

| Client | Fetch ms (median) | JA4 | h2 Akamai hash | Notes |
|---|---|---|---|---|
| wreq (Rust, Chrome149) | 268 | t13d1516h2_8daaf6152771_d8a2da3f94cd | 52d84b11737d980aef856699f885ca86 | the fastest; a Rust lib, needs a bridge from Python |
| curl_cffi (chrome131) | 422 | t13d1516h2_8daaf6152771_02713d6af862 | 52d84b11737d980aef856699f885ca86 | the incumbent |
| http-tls (Rust+BoringSSL) | 300 then 10263, 10249, 10309, 10269 | t13d1517h2_8daaf6152771_b6f405a00624 | 52d84b11737d980aef856699f885ca86 | the connection reuse stalls ~10 s per request after the first: disqualified |

The h2 fingerprint is IDENTICAL in all three: every one of them is convincing Chrome at the HTTP/2 layer.
They differ in TLS cipher ordering (the JA4 suffix) and in speed. Multi-URL retest: wreq via the sidecar
vs curl_cffi direct = 397 vs 403 ms (parity), so the single-URL 1.57x is server variance, not a client edge.

Verdict: curl_cffi stays. wreq is the measured-faster single-URL alternative with a bridge cost,
http-tls is disqualified by its own stalls (a real bug in its pool reuse, reproducible 4/4).

## The wall test: wreq vs curl_cffi on challenge-walled sites (2026-12-17)

| Site | curl_cffi (chrome131) | wreq (Chrome149) |
|---|---|---|
| courtlistener.com (AWS WAF) | 200, 55,902 b, no challenge | 200, 55,902 b, no challenge |
| thethirdturn.com (AWS WAF) | 202, 2,263 b, CHALLENGE | 202, 2,075 b, CHALLENGE |
| theregister.com | 200, 1,126,879 b | 200, 1,126,879 b |

The verdict: a TIE at the non-JS layer. Both clients carry the real Chrome TLS/h2 shape,
so the pure-fingerprint WAFs pass both, and the JS-challenge walls stop both equally
(neither runs JS). The "older Chrome gets blocked" intuition is not how the WAFs work:
real users run old Chromes, and the walls key on inconsistency and bot signals, not age.
wreq's newer profile is a marginal theoretical edge at most, unmeasured here.
Side find (fixed): the wreq client does not follow redirects by default (upstream PR #4):
the daemon now sets Policy::limited(10), without it a 301 came back as a 0-byte reply.

## The upstream PR batch, tested (2026-12-17): all neutral on our benchmark

| PR | Applied? | WCXB dev f1_macro | Verdict |
|---|---|---|---|
| trafilatura #1240 (inline elements in mixed blocks) | yes, clean | 0.8108 (base 0.8106) | NEUTRAL: +0.0002 = the noise, reverted |
| trafilatura #1238 (definition list semantics) | yes, clean | 0.8108 | NEUTRAL, reverted |
| trafilatura #1223 (heading in a list item) | markdown-only: the WCXB main_content does not score it | n/a | the markdown-quality check instead of the WCXB |
| curl_cffi #906 (stream handle reuse) / #907 (setopt tables) | hunks conflict on 0.17.2b1 | n/a | rejected: the warm fetch is already 1.4 ms, a manual port is microseconds |
| lxml PRs | target the 7.0 line | n/a | we are certified on 6.2.1 by policy |

The pattern: the upstream's open extraction fixes are each worth under a fifth of
a point on the real-page benchmark. The venv was restored after each test
(verified by the imports), so the tree is clean.
