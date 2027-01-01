#!/bin/bash
# Re-run of the two suites whose full tier was capped by the 13-page corpus.
cd ~/crawl
PY=~/crawl/.venv/bin/python
{
echo "=== FULL perf_memory-wcxb start $(date -u +%H:%M:%S) ==="
timeout 3000 "$PY" bench/comprehensive/run_suite.py perf_memory --pages 1497 --corpus wcxb && echo "EXIT=0 perf_memory-wcxb" || echo "EXIT=$? perf_memory-wcxb"
echo "=== FULL reliability_determinism start $(date -u +%H:%M:%S) ==="
timeout 3000 "$PY" bench/comprehensive/run_suite.py reliability_determinism --full && echo "EXIT=0 reliability_determinism" || echo "EXIT=$? reliability_determinism"
echo "FULL-REPAIR-DONE $(date -u +%H:%M:%S)"
} >> bench/comprehensive/RAW/full-runs.log 2>&1
