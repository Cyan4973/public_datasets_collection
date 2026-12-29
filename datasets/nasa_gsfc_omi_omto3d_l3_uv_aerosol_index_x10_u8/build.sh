#!/usr/bin/env bash
# Decode the downloaded OMI OMTO3d v004 daily UV aerosol index grids (local files only)
# into one uint8 [180][360] sample per day (999 -> 255, 888 -> 0, AI x 10 kept 1..254),
# drop days whose 999 (no-retrieval) fraction is >= 80%, and write the sample index plus
# per-day statistics.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_gsfc_omi_omto3d_l3_uv_aerosol_index_x10_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/omi_aer.py" selftest
python3 -I "$RECIPE_DIR/scripts/omi_aer.py" build "$DATA_ROOT" "$DATASET_ID" "$RECIPE_DIR/scripts/plan.tsv"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
