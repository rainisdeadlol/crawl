# Rust vs Python extraction lane: full evaluation

> Historical: the `rs-steal` lane (`CRAWL_RS_STEAL`) was removed in 0.2.0; see
> CHANGELOG.md. This records the evaluation that led to that decision.

Controlled comparison, same code (HEAD 5289e55), same machine, same session.
The only difference between lanes is `CRAWL_RS_STEAL` (unset = Python lane,
`CRAWL_RS_STEAL=1` = Rust lane). rs-trafilatura 0.1.1 installed in the venv.
Perf matrices were re-run back-to-back after the battery finished; the first
pass was discarded because the battery load inflated its timings (Python
single-medium measured 123.9 ms vs the committed baseline's 59.4 ms). The
re-run Python lane matches the baseline exactly (60.2 ms, identical quality
fingerprints), so only the re-run data is used below.

## Speed (bench/perf.py --runs 7 --skip-cli; bench/results/{rust-vs-python-py,rust-vs-python-rs}.json)

| Category | Config | Python med | Rust med | rs/py | Python p95 | Rust p95 | Throughput py -> rs (pps) |
|---|---|---:|---:|---:|---:|---:|---|
| import | crawl.pipeline, fresh process | 843.6 | 1080.3 | 1.28 | 843.6 | 1080.3 | - |
| single | small | 20.7 | 26.9 | 1.30 | 22.5 | 28.7 | 48.3 -> 37.2 |
| single | medium | 60.2 | 75.3 | 1.25 | 63.2 | 78.1 | 16.6 -> 13.3 |
| single | large | 541.5 | 733.7 | 1.36 | 552.4 | 783.4 | 1.8 -> 1.4 |
| js | cold browser (n=1) | 5845.4 | 6424.5 | 1.10 | - | - | - |
| js | warm render | 1546.9 | 1552.5 | 1.00 | 1570.6 | 1636.9 | - |
| batch | 4x medium, workers=1 | 1642.6 | 1962.7 | 1.20 | - | - | 2.4 -> 2.0 |
| batch | 4x medium, workers=2 | 834.4 | 836.5 | 1.00 | - | - | 9.6 -> 9.6 |
| batch | 4x medium, workers=4 | 1067.3 | 1073.5 | 1.01 | - | - | 15.0 -> 14.9 |
| batch | 4x medium, workers=8 | 1481.0 | 1575.0 | 1.06 | - | - | 21.6 -> 20.3 |
| warm | sequential medium | 64.2 | 78.7 | 1.23 | 67.9 | 84.0 | - |

Speed verdict: Python wins 8 of 11 categories outright, Rust wins 0, 3 are
within noise (cold browser n=1, workers=2, workers=4). Every extraction-bound
benchmark is slower in the Rust lane: small +30%, medium +25%, large +36%,
warm +23%, import +28%, batch w1 +20%. The steal adds a full rs-trafilatura
extraction pass per page on top of the Python one, and only pays off when it
replaces the result (which also changes the output, see below).

## Extraction quality (eval/runner.py, 35 fixtures; results in eval/results/eval_20261215_{234242,234459}.jsonl)

| Metric | Python | Rust |
|---|---:|---:|
| Field coverage, full suite | 61.0% | 61.6% (+0.6 pp) |
| Field coverage, regression set (13 fixtures) | 31.3% | 29.7% (-1.6 pp) |
| Sentinels gated passed | 144/213 | 144/213 |
| Completeness matches | 11/35 | 9/35 |
| Capabilities (applicable-cell recall) | 89.7% | 89.6% |

6 of 35 fixtures changed output. Wins for the Rust lane: challenge_page
(0 -> 28.6% coverage; the Python lane rejects the page as "unusable content")
and spa_delay_page (0 -> 28.6%). Losses: article_with_jsonld (42.9% -> 0%;
the page goes from complete to blocked), documentation_page (35.7% -> 28.6%),
and smaller shifts on full_surface_news (92.9% -> 100% coverage but 24090 ->
21409 chars) and metadata_rich_page (71.4% -> 78.6%). No sentinel changed
pass/fail; the net completeness-match count dropped by 2.

Root cause of the article_with_jsonld regression: the steal replaced our
45-char text with rs's 29-char extraction (measured directly on the port with
`CRAWL_RS_STEAL=1`). 29 chars is below the pipeline's `_TEXT_FLOOR` (40) in
crawl/_internal/policy.py, so `usable_text()` rejects the page and the whole
extract fails with "unusable content" where the Python lane scores 42.9%.
A shorter rs output can turn a working page into a hard failure.

## WCXB dev split (1,497 pages, established scorer at
the in-house WCXB evaluator, word-overlap macro F1 against the
benchmark's own evaluate.py; test split never touched)

| Metric | Python | Rust | delta |
|---|---:|---:|---:|
| Macro recall | 0.8701 | 0.9176 | +0.0475 |
| Macro F1 | 0.8109 | 0.8596 | +0.0487 |
| Macro precision | 0.8099 | 0.8498 | +0.0399 |

Rust wins on all 7 page types (e.g. collection +0.141, listing +0.088,
service +0.075, article +0.022). Per-page: 956 better, 239 worse, 302
unchanged; the worst regressions are individual pages (e.g. file 4547:
0.890 -> 0.112) where the steal swaps in a much shorter rs result. The
scorer only guards the length ratio, so a bad swap survives. Note the scorer
caches nothing and the two runs were sequential, so wall time here
(477 s py vs 423 s rs) is not a speed measurement.

## Recommendation

NO. Rust does not win on BOTH speed and extraction quality across the full
relevant evaluation, so it does not become the default.

- Speed: loses outright on 8/11 benchmarks, 0 wins, 3 ties; extraction-bound
  work is 25-36% slower (single small 20.7 -> 26.9 ms, medium 60.2 -> 75.3 ms,
  large 541.5 -> 733.7 ms, warm 64.2 -> 78.7 ms).
- Quality: split. It is ahead on the WCXB dev split (macro F1 +0.049,
  0.8109 -> 0.8596, wins every page type) and roughly flat on the 35-fixture
  eval (coverage +0.6 pp full suite, but -1.6 pp on the regression set and 2
  fewer completeness matches, sentinels identical at 144/213).
- It already produced one hard failure (article_with_jsonld: text below the
  40-char floor after the swap -> "unusable content"), so enabling it by
  default is a quality regression for a subset of pages, not just a speed
  cost.

Historical note: the `CRAWL_RS_STEAL` lane no longer exists (removed in
v0.2.0); these tables record the comparison that motivated the C ports. If a
default were ever wanted later, the
steal needs the length floor raised above `_TEXT_FLOOR` (or the swap gated on
the post-swap usable_text check) before it can be re-evaluated.
