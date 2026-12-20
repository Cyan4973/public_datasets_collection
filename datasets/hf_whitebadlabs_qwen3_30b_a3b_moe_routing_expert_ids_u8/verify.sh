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
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

# Independent re-derivation: hand-written ZIP/zip64 reader with per-member CRC-32 check,
# fixed NPY v1 header match, struct-based little-endian decode, byte comparison with
# every emitted sample, index field checks, alphabet / distinct-pick / duplicate checks.
python3 -I "$RECIPE_DIR/scripts/moe_routing.py" verify \
  --npz "$DL/qwen3moe_v1.npz" \
  --json "$DL/qwen3moe_v1.json" \
  --samples-dir "$DATA_ABS/samples/$DATASET_ID" \
  --index "$DATA_ABS/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ABS/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$DATA_ABS" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
