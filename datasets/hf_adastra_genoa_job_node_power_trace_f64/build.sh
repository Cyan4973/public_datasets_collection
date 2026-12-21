#!/usr/bin/env bash
# Build: decode the locally downloaded column chunks of the pinned Adastra parquet (no network)
# and write one little-endian float64 sample per selected job:
#   samples/<id>/node_power_w_f64/job<job_id>.bin   (node_power_consumption list, source order)
#   index/<id>/samples.jsonl, filtered/<id>/build_stats.json
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_adastra_genoa_job_node_power_trace_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I -B "$RECIPE_DIR/scripts/selftest_adastra_pq.py"
python3 -I -B "$RECIPE_DIR/scripts/adastra_power.py" build "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
