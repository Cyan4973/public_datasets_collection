#!/usr/bin/env bash
# Build: local files only. Runs the decoder self-test, then for each of the 14
# pinned local yearly zips re-checks size and the pinned member table (CRC32 /
# sizes), extracts the 12 day-11 dekadal v4.1.0 maps, decodes each 1824x1200
# LZW-tiled GeoTIFF with the pure-Python decoder, checks the GDAL checksum,
# version, legend, alphabet 0..8 and spot checks, and writes one raw uint8
# raster per map plus the sample index (scripts/edo_cdi.py build).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="jrc_edo_combined_drought_indicator_class_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/edo_cdi.py" selftest
python3 -I "$RECIPE_DIR/scripts/edo_cdi.py" build --data-dir "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
