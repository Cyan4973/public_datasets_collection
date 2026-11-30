#!/usr/bin/env bash
# Decode the pinned planar_clean TIFF frames (local files only) into raw uint8
# rasters, one sample per frame, plus the sample index and ingest statistics.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="hf_pivtools_turbulent_channel_synthetic_particle_images_u8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/piv_frames.py" selftest
python3 -I "$RECIPE_DIR/scripts/piv_frames.py" build \
  --pins "$RECIPE_DIR/pins.tsv" \
  --downloads "$DATA_DIR/downloads/$DATASET_ID" \
  --samples-dir "$DATA_DIR/samples/$DATASET_ID" \
  --index "$DATA_DIR/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_DIR/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$DATA_DIR"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
