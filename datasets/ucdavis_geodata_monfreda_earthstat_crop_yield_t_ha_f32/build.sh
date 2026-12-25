#!/usr/bin/env bash
# From the local zip only: for each of the 80 crops in crops.tsv, inflate the
# <crop>_YieldPerHectare.tif member, untile the 4320x2160 PackBits float32
# raster, keep cells with value > 0 and finite in row-major order, and write
# them unchanged as raw little-endian float32 (one sample per crop), plus the
# sample index.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ucdavis_geodata_monfreda_earthstat_crop_yield_t_ha_f32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
mkdir -p "$LOG_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1

ZIP="$DOWNLOAD_DIR/Monfreda_YieldPerHectare.zip"
if [ ! -s "$ZIP" ] || [ ! -s "$DOWNLOAD_DIR/download_receipt.tsv" ]; then
  echo "FATAL: run download.sh first ($ZIP missing)" >&2
  exit 1
fi
python3 -I "$RECIPE_DIR/scripts/monfreda.py" selftest
python3 -I "$RECIPE_DIR/scripts/monfreda.py" build "$ZIP" "$RECIPE_DIR/crops.tsv" "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
