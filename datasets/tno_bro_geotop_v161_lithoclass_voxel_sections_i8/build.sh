#!/usr/bin/env bash
# Decode the downloaded DAP4 planes (local files only), apply the pinned dataset-wide
# z crop (indices 0..299) and the per-plane all-fill y-run trim, and emit one raw
# int8 sample per x plane and variable, plus the sample index.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="tno_bro_geotop_v161_lithoclass_voxel_sections_i8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/dap4.py" selftest
python3 -I "$RECIPE_DIR/scripts/geotop.py" check-meta "$DATA_ROOT/downloads/$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/geotop.py" build --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
