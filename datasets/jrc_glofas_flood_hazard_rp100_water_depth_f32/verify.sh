#!/usr/bin/env bash
# Verify: local files only. Re-runs the self-test, re-checks tile SHA-256s
# and masks against the download receipts, re-decodes every tile with the
# independent decoder B (whole 11999-pixel depth and mask rows stitched from
# clipped blocks, permanent-water pixels removed with itertools.compress,
# nodata with a C-level filter) and requires byte equality with each emitted
# sample (no trailing bytes), recomputes the value statistics from the stored
# float32 bit patterns (min/max, distinct count, 0.001 m lattice, f16-exact
# count, < 0.1 m and >= 10 m counts, non-finite count) and compares them with
# the index, rejects degenerate samples (NaN/inf/negative, > 1% exact zeros,
# < 100,000 values, < 100 distinct values, one value >= 80%), duplicates and
# stray files, and checks manifest sample_count / total_size_bytes
# (scripts/glofas_depth.py verify).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="jrc_glofas_flood_hazard_rp100_water_depth_f32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/glofas_depth.py" selftest
python3 -I "$RECIPE_DIR/scripts/glofas_depth.py" verify --data-dir "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
