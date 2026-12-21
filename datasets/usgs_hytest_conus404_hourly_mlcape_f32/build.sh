#!/usr/bin/env bash
# Stitch one complete 1015x1367 float32 MLCAPE field per kept hour (every 6th
# hour of each pinned 144-hour block) from the downloaded zarr chunks. Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usgs_hytest_conus404_hourly_mlcape_f32"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/selftest_stitch.py"
python3 -I "$RECIPE_DIR/scripts/conus404_mlcape.py" build --data-dir "$DATA_DIR"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
