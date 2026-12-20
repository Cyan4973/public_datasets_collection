#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ABS="$DATA_DIR" ;; *) DATA_ABS="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_whitebadlabs_qwen3_30b_a3b_moe_routing_expert_ids_u8"
LOG_DIR="$DATA_ABS/logs/$DATASET_ID"
DL="$DATA_ABS/downloads/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

for f in qwen3moe_v1.npz qwen3moe_v1.json README.md; do
  [ -s "$DL/$f" ] || { echo "FATAL: missing $DL/$f; run download.sh first" >&2; exit 1; }
done

python3 -I "$RECIPE_DIR/scripts/moe_routing.py" selftest
python3 -I "$RECIPE_DIR/scripts/moe_routing.py" build \
  --npz "$DL/qwen3moe_v1.npz" \
  --json "$DL/qwen3moe_v1.json" \
  --samples-dir "$DATA_ABS/samples/$DATASET_ID" \
  --index "$DATA_ABS/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ABS/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$DATA_ABS"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
