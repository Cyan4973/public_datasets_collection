#!/usr/bin/env bash
# Decode IFD 0 (full-resolution 5700x4800 int16) of each pinned CCRS MODIS
# Snow_GrainSize_1.0km GeoTIFF from local files only and emit one raw
# little-endian int16 sample per 10-day composite plus the sample index.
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
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1

if [ ! -s "$DOWNLOAD_DIR/download_receipts.tsv" ] || ! cmp -s "$RECIPE_DIR/sources.tsv" "$DOWNLOAD_DIR/sources.tsv"; then
  echo "FATAL: run download.sh first (missing receipts or plan differs from the downloaded one)" >&2
  exit 1
fi
python3 -I -B "$RECIPE_DIR/scripts/ccrs_cog.py" selftest
python3 -I -B "$RECIPE_DIR/scripts/build_samples.py" check-rights "$DOWNLOAD_DIR/meta/ccrsmodisalbedo.yaml"
python3 -I -B "$RECIPE_DIR/scripts/build_samples.py" build "$RECIPE_DIR/sources.tsv" "$DOWNLOAD_DIR" "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
