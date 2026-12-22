#!/usr/bin/env bash
# Build per-calendar-month (allocation begin_time) uint64 samples of the IBM
# CSM per-job-node InfiniBand counters ib_tx / ib_rx of LLNL Lassen from the
# locally downloaded LAST tables. Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="llnl_last_lassen_job_node_infiniband_traffic_u64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DL="$DATA_ROOT/downloads/$DATASET_ID"
NODE_CSV="$DL/final_csm_allocation_node_history.csv"
ALLOC_CSV="$DL/final_csm_allocation_history_hashed.csv"
NODE_BYTES=715091060
ALLOC_BYTES=361768711

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

for pair in "$NODE_CSV:$NODE_BYTES" "$ALLOC_CSV:$ALLOC_BYTES"; do
  f="${pair%%:*}"; b="${pair##*:}"
  [[ -f "$f" ]] || { echo "FATAL: missing $f; run download.sh first" >&2; exit 1; }
  [[ "$(stat -c %s "$f")" == "$b" ]] || { echo "FATAL: $f size mismatch" >&2; exit 1; }
done

python3 -I "$RECIPE_DIR/scripts/build_lassen_ib.py" \
  --node-csv "$NODE_CSV" --alloc-csv "$ALLOC_CSV" --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
