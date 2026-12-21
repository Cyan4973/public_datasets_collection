#!/usr/bin/env bash
# Build raw uint8 per-slice quantiser_scale samples from the local newsreel MPEG-2 files.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="internetarchive_universal_newsreels_mpeg2_slice_quantiser_scale_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
JOBS="${BUILD_JOBS:-4}"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID jobs=$JOBS"

python3 -I "$RECIPE_DIR/scripts/selftest.py"
python3 -I "$RECIPE_DIR/scripts/build_samples.py" \
  "$RECIPE_DIR/sources.tsv" \
  "$DATA_ROOT/downloads/$DATASET_ID/files" \
  "$DATA_ROOT/samples/$DATASET_ID" \
  "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  "$DATA_ROOT/filtered/$DATASET_ID/build_stats.json" \
  "$JOBS"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
