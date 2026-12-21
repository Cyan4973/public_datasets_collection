#!/usr/bin/env bash
# Verify: local files only. Re-runs the decoder self-test, then for every map
# re-checks the pinned source SHA-256, re-decodes it with the table decoder
# AND an independent bit-serial prefix/suffix LZW decoder (all 120 tiles),
# requires byte equality with the emitted sample, and re-checks index fields,
# value range 0..30, ocean (0) share bounds, >= 20 land classes per map, all
# 30 classes present across maps, geographic spot checks, no duplicate or
# constant rasters, and manifest totals (scripts/koppen.py verify).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="beck2023_koppen_geiger_cmip6_0p1deg_climate_class_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/koppen.py" selftest
python3 -I "$RECIPE_DIR/scripts/koppen.py" verify --data-dir "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
