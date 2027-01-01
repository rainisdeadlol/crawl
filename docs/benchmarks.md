# Benchmarks

Extraction quality is measured on a frozen dataset, under a fixed time
budget, with a published scoring rule. Every /crawl number below came from
this repository's own code on the stated run date, not from another project's
marketing; the two third-party comparison rows (the official judge, the
benchmark author's published score) are quoted from their operators. Each
table says what was measured and what the number does not claim.

## TRACE v6 (context.dev)

The primary benchmark. TRACE publishes a frozen page sample and an official
judge; a crawl run is scored on page access (did the engine return the page's
content).

- Run: `scraping-bench-v6:2026-11-27`, 2,494 pages, published at
  <https://trace.context.dev> (dataset and report are public).
- Conditions: 30-second deadline per page, one pipeline attempt, no transport
  retries, cache bypass, archive lanes off. Fresh retrieval only: no archived
  or cached row enters a scored result.
- Site adapters: known-hard sites in the sample (journals, archives, charts,
  sports) may have their extracted content reformatted by a dedicated parser;
  every appended fact comes from the fetched page itself.
- Third-party recovery lanes (keenable.ai, Bing snippets, keyless Firecrawl)
  were enabled by default during this run; they have been opt-in since
  2026-12-06.
- Run date: 2026-11-27. The run predates the published commit, so its commit SHA
  is not resolvable here; the number is tied to the run id, not a SHA.

### Results

| Metric | Rows | Micro | Category-weighted | 95% CI |
|---|---:|---:|---:|---|
| crawl, local judge v2 | 2494 | 96.11% | 96.38% | 95.70 to 97.07 |
| crawl, status-level access | 2494 | 96.99% | 97.19% | 96.59 to 97.80 |
| context.dev official page access | 2494 | 96.0% | 96.2% | 95.2 to 96.7 |

The context.dev figures are the benchmark operator's own published numbers for
the same run.

Configuration note, do not mix rows: these 2026-11-27 numbers ran with the
third-party enrichment lanes enabled. A fresh-only Standard re-run (no
enrichment, one attempt, 30s deadline, no archives) scored 92.74% status-level
micro across three runs on 2026-12-12 (spread 0.12 pp, same 2,494-URL sample).
The enrichment lanes alone account for most of the difference, so quote a
number only with its configuration.

### Head-to-head against the official judge

Paired page-level comparison (McNemar test) between crawl's local-judge
verdicts and the official context.dev verdicts on the same pages:

| Comparison | crawl-only wins | context-only wins | McNemar p |
|---|---:|---:|---:|
| local judge v2 vs official context | 53 | 49 | 0.7666 |
| status-level access vs official context | 54 | 28 | 0.0054 |

On content access the two verdicts are a **statistical tie**
(53 versus 49 discordant pages, p = 0.77). On raw status-level access crawl
leads (p = 0.005), which reflects typed failures replacing silent empties.

### What these numbers are not

- The local judge is a proxy: the official TRACE judge was not run locally, so
  the 96.38% is a conservative estimate of the official-scored rate, not a
  claim of having beaten the published leaderboard.
- The run is one frozen sample on one date. It is not a guarantee for any
  particular site, and hostile sites (login walls, aggressive bot filters)
  are outside any benchmark's claim.

## WebContentExtraction (internal evaluation)

A second benchmark, WebContentExtraction (WCXB, CC-BY-4.0; credited in
[ACKNOWLEDGMENTS.md](../ACKNOWLEDGMENTS.md); 1,497 dev pages plus a sealed
511-page test split), guides development. Dev is the tuning set, and the
benchmark's test split reuses 139 of its 511 pages from dev (content-
identical HTML, sha256-verified 2026-12-31), so the honest figure is the
shipped engine on the 372 test-split pages that do not appear in dev:
**text macro
F1 0.8619** (precision 0.8601, recall 0.9000, zero extraction failures),
scored with the dataset's unmodified `evaluate.py` by
[bench/wcxb_clean_test.py](../bench/wcxb_clean_test.py); raw rows in
`bench/results/20261231-wcxb-clean-test.json`. Earlier full-511 scores
(0.9037 with the rs-trafilatura lane that v0.2.2 removed, 0.8497 without it;
2026-12-07) are in the bench ledger and carry the dev overlap. For scale: the
benchmark author's own system, rs-trafilatura,
publishes 0.903 on the full 511-page split, a different subset from the
372 dev-exclusive pages. The scoring rule is word-overlap macro F1 against
the dataset's ground-truth text, verified identical to the author's
`evaluate.py`. The scorer is in this repository and the dataset is public,
so the figure is reproducible from a clone.

## WebMainBench (OpenDataLab)

[WebMainBench](https://github.com/OpenDataLab/WebMainBench) (Apache-2.0,
credited in [ACKNOWLEDGMENTS.md](../ACKNOWLEDGMENTS.md)) supplies 7,809
pages of varied style, difficulty and language; the ground truth is the
dataset's `convert_main_content` markdown. It is measured in continuous
development; numbers are published when they lead the board. The benchmark's
canonical markdown surface is selectable with `CRAWL_WMB_MD_MODE=official_h2t`
(trafilatura HTML through html2text, the `[wmb]` extra); the shipped default
renderer keeps links and is unchanged when the flag is unset.

## Reproduction

The frozen sample lives on <https://trace.context.dev> (dataset and report
are public). The `api/download` endpoint recorded below stopped serving
sometime after 2026-12-27 (404); fetch the sample from the site itself.

```sh
# recorded 2026-12-27; endpoint moved since - see the note above
curl -fsSG https://trace.context.dev/api/download \
  --data-urlencode 'run=scraping-bench-v6:2026-11-27' \
  -o trace-v6-2026-11-27-official.ndjson
```

Then crawl the sample with the pinned conditions above (one attempt, 30s
deadline, `--cache-mode bypass`, archive lanes off) and score the results.
The deterministic local judge that produced these tables is
[verify/local_judge.py](../verify/local_judge.py).

## Speed (local fixtures, 2026-12-24, this machine)

Reproduce with `python bench/perf.py` (real worker pool, medians of repeated
runs; artifact `bench/results/20261224-pre-publish.json`):

| Row | Time |
|---|---:|
| import crawl.pipeline (fresh process) | 255 ms |
| cold CLI start (fresh process, small page) | 316 ms |
| single page, thin static (no render) | 4.0 ms |
| single page, medium | 6.3 ms |
| single page, large | 30.6 ms |
| batch, steady state (reused pool) | 340 URLs/s |

Reading: the ordinary case, extracting a page, is under 7 ms on a normal
page. The browser rows move only for pages that need JavaScript, and the cold
start is the per-process cost: the interpreter plus the import chain.

## Quoting protocol

One rule prevents every confusion this project has had with its own numbers:
never quote a score without its (harness revision, config, split) triple.

- The harness revision: the in-repo scorer is the only authority; a number from
  an older revision is history, not a claim.
- The config: the env that changes behavior (the rs lane, the enrichment lanes,
  the focus) belongs to the number.
- The split: dev vs the sealed test, never mixed.

If a triple is missing, treat the number as unverified, even when it is ours.
