#!/usr/bin/env bash
# Decode the pinned fringe-frame PNGs (local files only) into raw uint8
# 960x960 images, one sample per frame, plus the sample index and stats.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="hf_fppmlbench_virtus_fringe_projection_images_u8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/fpp_frames.py" selftest
python3 -I "$RECIPE_DIR/scripts/fpp_frames.py" build \
  --pins "$RECIPE_DIR/pins.tsv" \
  --downloads "$DATA_DIR/downloads/$DATASET_ID" \
  --samples-dir "$DATA_DIR/samples/$DATASET_ID" \
  --index "$DATA_DIR/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_DIR/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$DATA_DIR"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
