#!/usr/bin/env bash
# One TRACE v6 run under the documented conditions. Usage: bench/trace_run.sh OUT.jsonl
# TRACE_AUDIT_DIR must hold trace-urls.txt (the 2,494 sample URLs).
set -euo pipefail
A=${TRACE_AUDIT_DIR:?set TRACE_AUDIT_DIR to the directory holding trace-urls.txt}
OUT=${1:?usage: trace_run.sh OUT.jsonl}
echo "ip=$(curl -s --max-time 10 ifconfig.me) at=$(date -u +%FT%TZ) rev=$(git rev-parse --short HEAD)" >> "$A/run-log.txt"
readarray -t URLS < "$A/trace-urls.txt"
CRAWL_FRESH_ONLY=1 uv run crawl --no-retry --cache-mode bypass --workers 8 --deadline 30 "${URLS[@]}" > "$OUT" || true
uv run python bench/trace_eval.py "$OUT"
