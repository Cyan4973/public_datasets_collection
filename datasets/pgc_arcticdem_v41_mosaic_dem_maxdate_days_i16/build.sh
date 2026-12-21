#!/usr/bin/env bash
# Build: local files only. Runs the decoder self-test (including the imported
# sibling decoder's own self-test), then decodes IFD 0 of each of the 46
# pinned local maxdate COGs into one raw row-major 3131 x 3131 little-endian
# int16 raster per tile plus the sample index (scripts/arcticdem_maxdate.py
# build). Fails on negative or out-of-band dates, more than 35% nodata, one
# value filling >= 80% of a tile, a density or STAC end_datetime mismatch.
# Tiles are decoded in parallel (ARCTICDEM_WORKERS, default 8).
# Requires the accepted sibling recipe datasets/pgc_arcticdem_v41_mosaic_dem_count_u8/
# (its scripts/arcticdem_maxdate.py supplies the BigTIFF parser and LZW decoders).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="pgc_arcticdem_v41_mosaic_dem_maxdate_days_i16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/arcticdem_maxdate.py" selftest
python3 -I "$RECIPE_DIR/scripts/arcticdem_maxdate.py" build --data-dir "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
