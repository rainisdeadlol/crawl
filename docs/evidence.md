# Evidence harness

The harness lives next to the code it scores: clone once, re-derive every
number below.

## What the harness is

`eval/runner.py` serves the 35 committed fixtures (`eval/fixtures/`, 34 HTML
+ 1 PDF) from a localhost server, runs the engine against each, and scores
presence rules, applicable-cell recall, coverage floors and sentinel gates.
Stdlib-only scoring: recorded runs re-score offline, no network needed.

    .venv/bin/python eval/runner.py     # fresh run, writes eval/results/

## Current scoreboard

Run `eval_20261230_174906`, 35 fixtures, scored live:

| Metric | Value |
| --- | ---: |
| Fixtures | 35 (34 HTML + 1 PDF) |
| Blocked rate | 11.4% (4/35) |
| Coverage, full set (14 scored fields) | **64.5%** |
| Coverage, regression set (original 13) | 35.2% (floor 34.1%) |
| Sentinels gated passed | 213/213 |
| Markdown integrity | 30/35 present, 148/167 headings, 48/48 tables preserved, 0 tag leaks |
| Useful score, category-weighted | 95.5% (+/-8.7 pp) |

## Scoring contract

Completeness is derived harness-side from sentinel ground truth: every
sentinel passes = complete, none = blocked, some = partial; a fixture with
no sentinels is decided by text and title presence. The engine reports no
self-assessed completeness.

Known gap: `pdf_sample` scores blocked where partial is expected. The PDF
lane extracts 2/14 fields and no text. That is an extraction gap, not a
scoring artifact.

## Boundary

- Every scoreboard number re-derives from files in this tree. None needs a
  live crawl of the internet: the fixtures are committed and served locally.
- The scorer is stdlib-only. Recorded results re-score without installing
  the engine; `eval/runner.py` imports the engine only inside `main()`.
- The harness tests run in the main battery (`tests/eval_harness/`), so the
  scorer cannot rot silently.
