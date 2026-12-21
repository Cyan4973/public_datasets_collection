#!/usr/bin/env bash
# Verify: local files only. Re-runs the decoder self-test, then for every map
# re-checks the pinned zip member table, re-decodes the source TIFF with the
# independent bit-serial reference LZW decoder, requires byte equality with
# the emitted sample, and re-checks index fields, GDAL checksum, v4.1.0/final
# metadata, alphabet 0..8, outside-domain share and identical outside mask,
# mode share < 0.80, spot checks, no duplicate or constant rasters, and
# manifest totals (scripts/edo_cdi.py verify).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="jrc_edo_combined_drought_indicator_class_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/edo_cdi.py" selftest
python3 -I "$RECIPE_DIR/scripts/edo_cdi.py" verify --data-dir "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
