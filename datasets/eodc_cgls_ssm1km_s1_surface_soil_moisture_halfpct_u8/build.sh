#!/usr/bin/env bash
# Build: local files only. Runs the decoder self-test, then decodes IFD 0 of
# each of the 524 pinned local COGs (size, MD5 and download_plan SHA-256
# re-checked), applies the fixed content rule (>= 25 % retrieved SSM cells
# 0..200, no single code >= 80 %, >= 50 distinct codes) and writes one raw
# 600x600 uint8 raster per kept tile-day plus the sample index and
# filtered/<id>/ingest_stats.json (scripts/ssm.py build).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="eodc_cgls_ssm1km_s1_surface_soil_moisture_halfpct_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/ssm.py" selftest
python3 -I "$RECIPE_DIR/scripts/ssm.py" build --data-dir "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
