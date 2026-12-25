#!/usr/bin/env bash
# Decode F1_Fire_pixel_radiance from the pinned SLSTR SL_2_FRP FRP_in.nc files
# (local files only) and emit one raw little-endian float64 sample per granule
# (all detected fire pixels, stored fire order), plus the sample index and a
# build summary.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mpc_sentinel3_slstr_frp_fire_pixel_f1_radiance_bt_mir_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"
export PYTHONDONTWRITEBYTECODE=1

python3 "$RECIPE_DIR/scripts/frp.py" selftest
python3 "$RECIPE_DIR/scripts/frp.py" build --data-root "$DATA_ROOT" --plan "$RECIPE_DIR/granules.tsv"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
