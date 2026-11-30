#!/usr/bin/env bash
# Decode the downloaded amm Zarr chunks of every pinned shot, trim each of the
# 78 channels at the shot's EFIT cut-off (amm/tcutoff on the 0.2 ms grid), and
# write one raw little-endian float64 (channel, time) array per shot.
# Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fairmast_amm_efit_vessel_induced_current_f64"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/blosc_lz4.py" selftest
python3 -I "$RECIPE_DIR/scripts/amm_common.py" build \
  --data-dir "$DATA_DIR" --layout "$RECIPE_DIR/layout.json" --shots "$RECIPE_DIR/selected_shots.tsv"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
