#!/usr/bin/env bash
# Build: local files only. Self-tests the TIFF/zip reader on synthetic inputs,
# then writes each selected GEBCO_2026 TID tile (n90.0_s0.0_w-90.0_e0.0 and
# n0.0_s-90.0_w90.0_e180.0) as one raw int8 sample of 21600 x 21600 cells in
# raster row order, every cell kept (nodata 127 in place), plus the sample
# index and ingest statistics (scripts/gebco_tid.py).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="gebco_2026_tid_bathymetry_source_type_grid_i8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/gebco_tid.py" selftest
python3 -I "$RECIPE_DIR/scripts/gebco_tid.py" build --data-dir "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
