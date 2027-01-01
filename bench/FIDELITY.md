# WCXB dev-split fidelity ledger

Benchmark: the WCXB dataset dir (WCXB_DIR) dev split (1,497 pages), the
official word-F1 scorer. test/ stays SEALED. Harness: the in-house WCXB
evaluator pinned to the current tree.

## Wave 1: the baseline and the attribution (measured)

| Metric | Value |
|---|---|
| f1_macro baseline | 0.8106 (recall_macro 0.8714), 1,497 pages, all ok |
| Weak types | product 0.577, collection 0.567, listing 0.604 (precision 0.52-0.61) |
| Strong types | article 0.921, documentation 0.901 |
| The loss class | OVER-EXTRACTION: FN empty in the samples; the pred ships UI component soup around the main region |
| The empty-GT pages | 21 of 1,497, pinned at 0.0; returning nothing would be refused score-gaming |
| The oracle ceiling (GT-cap probe) | +0.0224 macro (weak types 0.6012 -> 0.7014 capped), clears the +0.005 gate |
| The knobs | default 0.6635 beats favor_precision 0.5991 on the 50 weak pages |
| The pred position profile | precision falls monotonically: Q1 0.768 -> Q5 0.382 |
| The paragraph profile | D1 0.80 -> D10 0.58: the tail is noisy but not junk |

## Wave 1 verdict

The opportunity is real (+0.0224 ceiling) but no ready mechanism reaches it: the
knobs lose, the tail cut trades recall (0.58 informative in the last decile),
and the leak is diffuse (no dominant DOM family). A segment-level density
cut would need its own oracle ceiling first.

## Reconcile before trusting deltas

The plan's table records 0.8225 champion; this harness revision gives 0.8106.
Same dataset, different harness vintages: pick ONE harness and re-baseline
before any cut is accepted.

## Wave 2: the segment-level cut probes (measured)

| Probe | Result |
|---|---|
| The paragraph-oracle (keep any paragraph with >=1 ref token) | +0.0136 macro (n=320): real, 60% of the GT-cap ceiling |
| The text-only rules: min-4-words, drop-repeated-3x, drop-digit-heavy, combined | ALL LOSE to the baseline (0.590-0.606 vs 0.6088) |
| The DOM-backed scoring | the record exposes no per-block provenance (fields: links/images/iframes/citations/json_ld/structured_data only): needs plumbing |

Verdict: the segment cut is worth +0.0136 at best and its only viable signal
is DOM-side, which the output contract does not currently carry; per-block
provenance through the record would be the prerequisite.

## Wave 3: the DOM-origin discriminator (measured)

Per-paragraph DOM origin features over 120 weak pages:
- every tag/class family scores 0.69-1.00 informative (only em at 0.38),
  chrome-classed paragraphs are too rare to reach the top 16.
- the paragraph drop is therefore all-recall-loss: 88% of paragraphs carry
  a reference token, and the GT is a SUBSET of each paragraph's words.

Verdict: the +0.0136 paragraph-oracle is unreachable by segment rules -
the excess is WITHIN paragraphs, which is content selection, not trimming.
The class is fenced on the current tree (re-confirmed with fresh numbers;
the earlier fence verdict holds). The reachable fidelity levers left:
upstream improvements (the PR route) and a content-selection mechanism,
which is research, not a rule.
