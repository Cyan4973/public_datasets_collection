#!/usr/bin/env bash
# build for pangaea_mosaic_polarstern_sigma_s6_ice_radar_image_u8 (local files only).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="pangaea_mosaic_polarstern_sigma_s6_ice_radar_image_u8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

DL="$DATA_ROOT/downloads/$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/s6_tiff.py" selftest
# The pinned selection must still follow from the local data matrices.
pairs=()
for id in 929434 929435 929438 929439 929440; do pairs+=("$id=$DL/matrices/PANGAEA.$id.txt"); done
python3 -I "$RECIPE_DIR/scripts/s6_select.py" select "$DL/selection.build.tsv" "${pairs[@]}"
python3 -I "$RECIPE_DIR/scripts/s6_select.py" compare "$DL/selection.build.tsv" "$RECIPE_DIR/files.tsv"
python3 -I "$RECIPE_DIR/scripts/s6_tiff.py" build \
  --table "$RECIPE_DIR/files.tsv" \
  --download-dir "$DL" \
  --samples-dir "$DATA_ROOT/samples/$DATASET_ID" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
