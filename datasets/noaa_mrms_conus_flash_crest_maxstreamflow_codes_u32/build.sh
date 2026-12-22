#!/usr/bin/env bash
# Decode the 9 downloaded MRMS FLASH CREST maximum-streamflow GRIB2 objects (local files only)
# into one little-endian uint32 code field per object, plus the sample index.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_mrms_conus_flash_crest_maxstreamflow_codes_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/mrms_flash.py" selftest
python3 -I "$RECIPE_DIR/scripts/mrms_flash.py" build "$DATA_ROOT" "$DATASET_ID" "$RECIPE_DIR/scripts/plan.tsv"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
