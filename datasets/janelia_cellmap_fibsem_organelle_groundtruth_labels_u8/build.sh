#!/usr/bin/env bash
# Decode the pinned CellMap ground-truth crops (all/s0, zstd zarr v2) into raw
# uint8 class-code volumes, one sample per crop. Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="janelia_cellmap_fibsem_organelle_groundtruth_labels_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -B "$RECIPE_DIR/scripts/cellmap_labels.py" selftest

# Re-check the pinned listings and crop metadata before decoding.
python3 -I "$RECIPE_DIR/scripts/download_helper.py" validate \
  --crops "$RECIPE_DIR/scripts/crops.tsv" \
  --download-dir "$DATA_ROOT/downloads/$DATASET_ID"

python3 -B "$RECIPE_DIR/scripts/cellmap_labels.py" build \
  --crops "$RECIPE_DIR/scripts/crops.tsv" \
  --download-dir "$DATA_ROOT/downloads/$DATASET_ID" \
  --samples-dir "$DATA_ROOT/samples/$DATASET_ID" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
