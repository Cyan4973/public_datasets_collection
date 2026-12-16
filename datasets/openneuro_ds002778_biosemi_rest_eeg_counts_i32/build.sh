#!/usr/bin/env bash
# Build one channel-major little-endian int32 sample (32 scalp channels) per
# kept ds002778 BioSemi recording, from local downloads only.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="openneuro_ds002778_biosemi_rest_eeg_counts_i32"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_dir=$DATA_DIR"
python3 -I "$RECIPE_DIR/scripts/biosemi_bdf.py" selftest
python3 -I "$RECIPE_DIR/scripts/biosemi_bdf.py" check-description \
  --path "$DATA_DIR/downloads/$DATASET_ID/dataset_description.json"
python3 -I "$RECIPE_DIR/scripts/biosemi_bdf.py" build \
  --recipe-dir "$RECIPE_DIR" --data-dir "$DATA_DIR"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
