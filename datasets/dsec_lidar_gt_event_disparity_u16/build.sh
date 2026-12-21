#!/usr/bin/env bash
# Decode the validated DSEC disparity_event PNG members (local files only) into
# one raw little-endian uint16 640x480 raster per map.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="dsec_lidar_gt_event_disparity_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
export DATA_ROOT
python3 -I "$RECIPE_DIR/scripts/dsec_zip.py" selftest
python3 -I "$RECIPE_DIR/scripts/build_samples.py" "$RECIPE_DIR"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
