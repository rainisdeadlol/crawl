#!/bin/bash
# Serial full-tier measurement runs. ONE heavy job at a time (thermal ceiling).
# Each step appends EXIT=<rc> so the log is the audit trail. Skip-completed:
# a step is skipped if its dated JSON already exists in RAW.
cd ~/crawl
PY=~/crawl/.venv/bin/python
run() {
  local name="$1"; shift
  if command ls bench/comprehensive/RAW/$name/*.json >/dev/null 2>&1; then
    echo "SKIP $name (a recorded run already exists)"; return
  fi
  echo "=== FULL $name start $(date -u +%H:%M:%S) ==="
  timeout 3000 "$PY" bench/comprehensive/run_suite.py "$@" && echo "EXIT=0 $name" || echo "EXIT=$? $name"
}
{
run quality_wcxb quality_wcxb
run perf_memory perf_memory --pages 2000
run reliability_adversarial reliability_adversarial
run reliability_determinism reliability_determinism --full
run capability_matrix capability_matrix --full
run perf_throughput perf_throughput
run competitors competitors
} >> bench/comprehensive/RAW/full-runs.log 2>&1
echo "ALL-FULL-RUNS-DONE $(date -u +%H:%M:%S)" >> bench/comprehensive/RAW/full-runs.log
