#!/usr/bin/env bash
# Build: local files only. Runs the decoder self-test, then decodes each of the
# 42 pinned SLOSH MOM rasters straight out of the 9 local zips (member size and
# CRC32 re-checked against members.tsv), keeps the depth-bin cells (codes
# 1..21) in native row-major order, cross-checks the per-code counts against
# the producer's .tif.aux.xml HistCounts and .tif.vat.dbf Count column, and
# writes one raw uint8 sample per raster plus the sample index
# (scripts/slosh.py build).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nhc_slosh_mom_storm_surge_inundation_feet_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/slosh.py" selftest
python3 -I "$RECIPE_DIR/scripts/slosh.py" build --data-dir "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
