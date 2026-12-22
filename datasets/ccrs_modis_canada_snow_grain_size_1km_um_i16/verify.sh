#!/usr/bin/env bash
# Independently re-decode every pinned GeoTIFF (separate TIFF walker, ZSTD
# frame loop and unsigned predictor undo), byte-compare with the samples,
# check against the exact GDAL statistics embedded in each file, and re-check
# the zero-share drop rule, value bounds, degeneracy, index fields and
# manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ccrs_modis_canada_snow_grain_size_1km_um_i16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
mkdir -p "$LOG_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1

python3 -I -B "$RECIPE_DIR/scripts/build_samples.py" check-rights "$DOWNLOAD_DIR/meta/ccrsmodisalbedo.yaml"
python3 -I -B "$RECIPE_DIR/scripts/verify_samples.py" selftest
python3 -I -B "$RECIPE_DIR/scripts/verify_samples.py" "$RECIPE_DIR" "$DOWNLOAD_DIR" "$DATA_ROOT"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
