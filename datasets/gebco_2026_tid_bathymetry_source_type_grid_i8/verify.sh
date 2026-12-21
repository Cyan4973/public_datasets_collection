#!/usr/bin/env bash
# Verify: local files only. Self-tests an independent zip/TIFF reader
# (scripts/verify_gebco_tid.py shares no code with the builder), re-derives each
# tile's row-major int8 cells from the pinned zip (struct-level zip walk, raw
# deflate, own IFD parse, GeoTIFF tie point / pixel scale vs. tile origin) and
# compares every strip byte-for-byte with the sample; then re-checks the TID
# code set {0,10-17,40-48,70-72,127}, histograms and nodata counts vs. the index,
# regime sanity (no code >= 80%, >= 6 codes, direct and indirect present),
# sha256, distinct samples, and manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="gebco_2026_tid_bathymetry_source_type_grid_i8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/verify_gebco_tid.py" selftest
python3 -I "$RECIPE_DIR/scripts/verify_gebco_tid.py" verify --data-dir "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
