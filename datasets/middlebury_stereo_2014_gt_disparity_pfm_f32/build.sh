#!/usr/bin/env bash
# Copy the float32 payload of each pinned disp0.pfm byte-for-byte into one raw
# little-endian float32 sample per scene (rows bottom-to-top as stored, +inf
# kept), and write the sample index. Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="middlebury_stereo_2014_gt_disparity_pfm_f32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/middlebury_pfm.py" selftest
python3 -I -B "$RECIPE_DIR/scripts/middlebury_pfm.py" build \
  --data-root "$DATA_ROOT" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --samples-dir "$DATA_ROOT/samples/$DATASET_ID" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --resources "$RECIPE_DIR/scripts/resources.tsv"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
