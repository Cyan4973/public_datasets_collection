#!/usr/bin/env bash
# Decode the local gzip CSV responses into one float32 (ft^3/s) sample per
# accepted site-water-year. Uses only files under $DATA_DIR.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usgs_waterdata_iv_wy2024_discharge_cfs_f32"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1

echo "[$(date -Is)] build start dataset=$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/iv.py" build --sites "$RECIPE_DIR/sites.tsv" --data-dir "$DATA_DIR"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
