# Experiments

Binding protocol per experiment: hypothesis, predicted
measurable outcome, controlled change, reproducible benchmark, quality
regression check, resource measurements, KEEP / REVERT / INCONCLUSIVE
verdict. Every experiment on its own branch, merged only on KEEP with a
green gate. Paired same-window A/B via harness.paired_a_b.

## EXP-0: campaign baseline

HYPOTHESIS: n/a (not an experiment; the frozen reference point).
PREDICTION: n/a.
CHANGE: none.
MEASUREMENT: baseline gate 1782 passed, 0 failed (RAW/gate-baseline.log);
WCXB dev text F1 0.8112 vs ledger 0.8106 (+0.0006, extraction-neutral).
VERDICT: NOT-AN-EXPERIMENT (recorded so the file is never empty).

## EXP-1: is the ~115KB/page RSS growth a leak?

HYPOTHESIS: the RSS slope over unique pages is a live leak in the extraction
path.
PREDICTION: if live leak, repeating ONE page 500 times also grows RSS; if
content-dependent retention or fragmentation, the repeat slope is ~0.
CHANGE: none (measurement-only discriminators; probes are tracked at
experiments/EXP-1-memslope-discriminator.py and EXP-1b-memtrim.py).
MEASUREMENT (RAW-independent, probe stdout, 2026-12-27):
- UNIQUE-500: slope 90,847 bytes/page, RSS 242716 -> 278484 kB.
- REPEAT-500 (same page 500x): slope 0 bytes/page, RSS flat 278484 kB.
- UNIQUE-500 with malloc_trim(0) every 50 pages: slope 66,650 bytes/page.
QUALITY CHECK: none needed (no /crawl code changed).
RESOURCE MEASUREMENTS: /proc/self/status VmRSS every 50 pages; full-run
context 115,004 and 122,236 bytes/page over n=1497 (two runs), HWM ~284MB.
VERDICT: KEEP (the probes, not any /crawl change). Conclusion: NOT a live
leak. ~24KB/page is glibc arena retention (trimmable); ~67KB/page survives
trimming (retained content-derived allocations or unmap-locked arenas).
Attribution to a module requires tracemalloc: open, GAPS.

## Harness-bug experiments (measurement-infra findings, kept as lessons)

1. Determinism false mismatch: worker FileNotFoundError (double-suffix
   .html.html.gz path) counted as mismatch, reporting 37/50 nondeterministic.
   Fix separates worker_failed from genuine mismatches. Re-run: 50/50 across
   3 processes. Lesson: a 100% failure rate on exactly the pages touched by
   new code is a harness-bug signature; suspect the harness first.
2. Adversarial classifier poisoned by str(ExtractRecord): outcome search ran
   against the object repr instead of text/markdown/title. Fixed; planted
   markers moved to an explicit map after a stem-derivation bug produced
   PLANTED-many-links vs planted PLANTED-links.
3. make_tables newest-json selection: a later --smoke run shadowed the
   earlier --full run (determinism showed 10 instead of 50). Fixed to prefer
   tier=full.

## EXP-2: is extraction output deterministic across processes?

HYPOTHESIS: extraction is deterministic (the 2-run comparison said 50/50).
PREDICTION: n/a (this was a suite-hardening pass that found the opposite).
CHANGE: reliability_determinism.py now compares ALL N invocations pairwise
(the old code compared only runs 1-2 and silently ignored run 3).
MEASUREMENT: all-pairs full run found wcxb:0005 sha-unstable across 3
processes (49/50). Isolation chain (2026-12-27, probe stdout):
- In-process, 6 extractions of 0005: call 0 differs from calls 1-5
  (title+text sha; markdown identical). Output bimodal: 99,307-char soup vs
  8,089-char article.
- PYTHONHASHSEED pinned (0/1/2 x2 fresh processes): 5/6 one sha, 1/6 the
  other -> hash randomization ruled out as the sole cause.
- Plain trafilatura.extract on the same body, 6 fresh processes: 6/6
  identical -> NOT trafilatura.
- /crawl path with CRAWL_RS_TRAF=0 (Rust accelerator disabled), 6 fresh
  processes: 6/6 identical; determinism --full re-run: 50/50 across 3.
- /crawl default path (trafilatura_rs 2.4.0 importable and auto-installed by
  _install_rs, crawl/adapters/extract.py:747): bimodal across processes.
QUALITY CHECK: WCXB full re-scored with CRAWL_RS_TRAF=0: text F1 0.8112 /
markdown 0.8047, identical to the rs-enabled headline (the flip is rare:
1/50 sampled pages; aggregate F1 robust).
RESOURCE MEASUREMENTS: n/a.
VERDICT: KEEP for the measurement config (determinism suites must run with
CRAWL_RS_TRAF=0 until the accelerator is fixed). The /crawl product decision
(keep trafilatura_rs default-on with a nondeterministic core, or gate it) is
the owner's: the accelerator carries a measured 2.05x surface speedup and a
prior heap-corruption observation (commit 4c6d268 message), and this campaign
adds output nondeterminism on at least one page in 50. Candidate /crawl fix:
treat the rs install as opt-in (never auto-install) or fix the core.

No /crawl code-change experiments landed yet;
campaign measured first. Candidate hypotheses for the next wave live in
CEILINGS.md and bench/OPPORTUNITIES.md.


