#!/usr/bin/env bash
# Build little-endian int32 Kepler ffi-orig channel images from the local HDU pieces only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mast_kepler_ffi_orig_raw_counts_i32"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
[[ -s "$DATA_ROOT/downloads/$DATASET_ID/download_inventory.tsv" ]] || { echo "run download.sh first" >&2; exit 1; }
python3 -I "$RECIPE_DIR/scripts/kffi.py" build \
  --selection "$RECIPE_DIR/selection.tsv" \
  --hdu-dir "$DATA_ROOT/downloads/$DATASET_ID/hdu" \
  --inventory "$DATA_ROOT/downloads/$DATASET_ID/download_inventory.tsv" \
  --samples-dir "$DATA_ROOT/samples/$DATASET_ID" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
