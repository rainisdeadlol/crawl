# /crawl Ceilings and Bottleneck Attribution

Classification per bottleneck: measured (direct profile evidence), suspected
(indirect evidence, needs a targeted experiment), confirmed (experiment
landed), no-opportunity (cost exceeds any plausible gain).

Sources: scoreboard stage rows (perf_latency full profile, 2026-12-27),
throughput buckets, EXP-1 memory discriminators, bench/latency-map.md and
bench/OPPORTUNITIES.md (prior refutations stand; nothing here resurrects a
refuted bottleneck without new evidence).

## Stage shares (extraction path, full profile)

| Stage | Own share | Cumulative share | Class |
|---|---|---|---|
| extract entry (crawl/extract.py:349) | 0.60% | 99.92% | no-opportunity (thin) |
| _extract_base | 0.05% | 99.00% | no-opportunity |
| _extract_once_context | 0.85% | 97.35% | no-opportunity |
| _trafilatura_surface | 0.03% | 48.35% | measured (dominant subtree) |
| _trafilatura_surface_body | 0.20% | 48.30% | measured |
| _trafilatura_markdown | 0.02% | 24.29% | measured |
| render_markdown | (see scoreboard stage rows) | 24%+ | measured |

Reading: within the profiled frames, the trafilatura surface + markdown
rendering subtree carries most of the cumulative time. The 9 thin entry
frames sum to 1.84% own share, but crawl-owned code overall owns 30.2% of
the total (scoreboard stage rows, crawl_own_share_pct), with
extract_route_data alone at 9.29% own share. So /crawl-side optimization
headroom is real but concentrated in those owned frames, and the rest is
bounded by trafilatura itself.

## Per-bottleneck bounds

| Bottleneck | Evidence | Class | Theoretical max gain |
|---|---|---|---|
| Cold-start 175 ms vs warm 26 ms | perf_latency, paired n=7 | measured | 6.7x for process-per-page workloads if amortized to warm; warm cost is the floor |
| Large-page throughput 11.8 pages/s (100KB-1MB) | perf_throughput bucket, n=60 | measured | bounded by parsing+extraction of big DOMs; concurrency multiplies but per-page floor stands |
| RSS growth 67KB/page surviving malloc_trim | EXP-1b | suspected (mechanism unknown) | if fully eliminated: ~100MB saved per 1,497-page run; needs tracemalloc attribution before any claim |
| glibc arena retention ~24KB/page | EXP-1b | measured | recoverable with malloc_trim or allocator tuning (jemalloc); ~36MB per 1,497-page run |
| Deep-nesting content loss | adversarial fixture | measured (defect, not a perf bottleneck) | quality ceiling: full recall on pathological DOMs; unknown cost until root-caused |
| Script-text leakage | adversarial fixture | measured (defect) | same |
| Title metadata 0.53 | metadata suite, PRELIMINARY n=30 | suspected (needs full labeling) | unknown until n>=100 labels |
| trafilatura_rs accelerator | parked: PyPI 0.1.12 inert, git build unreleased | measured dead-end (do not re-test without a release) | repo speed-verdicts record 2.05x interleaved surface, -9.2% battery wall for the git build |

## Artifacts ruled out

- Worker ladder scaling: subprocess workers scale 32 -> 61 pages/s from 1 to
  4 workers on 13 unique pages; the 4-thread in-process trafilatura-rs path
  heap-corrupts (found during the C-port review). In-process
  threading of the Rust accelerator is a measured dead-end.
- The 2.4-4x thermal inflation: any absolute optimization claim measured on
  the measurement machine must be re-validated paired; ceilings above are ratios, not
  absolute promises.
