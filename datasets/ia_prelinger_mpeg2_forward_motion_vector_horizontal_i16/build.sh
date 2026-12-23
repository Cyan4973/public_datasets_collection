#!/usr/bin/env bash
# Build raw little-endian int16 forward-motion-vector (horizontal) samples from
# the local Prelinger MPEG-2 files: synthetic self-test, then a full
# macroblock-layer decode of every pinned film (one sample per film).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ia_prelinger_mpeg2_forward_motion_vector_horizontal_i16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
NPROC="$(nproc 2>/dev/null || echo 4)"
JOBS="${BUILD_JOBS:-$(( NPROC < 16 ? NPROC : 16 ))}"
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
