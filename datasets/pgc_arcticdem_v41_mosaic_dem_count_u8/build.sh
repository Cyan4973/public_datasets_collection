#!/usr/bin/env bash
# Build: local files only. Runs the decoder self-test, then decodes IFD 0 of
# each of the 60 pinned local count COGs into one raw row-major 3131 x 3131
# uint8 raster per tile plus the sample index (scripts/arcticdem_count.py
# build). About 0.5 s per tile; tiles are decoded in parallel
# (ARCTICDEM_WORKERS, default 8).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="pgc_arcticdem_v41_mosaic_dem_count_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/arcticdem_count.py" selftest
python3 -I "$RECIPE_DIR/scripts/arcticdem_count.py" build --data-dir "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
