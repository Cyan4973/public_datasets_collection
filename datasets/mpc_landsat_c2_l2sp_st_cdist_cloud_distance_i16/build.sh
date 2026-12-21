#!/usr/bin/env bash
# Decode the downloaded Landsat 8/9 C2 L2SP ST_CDIST COGs (local files only)
# into raw little-endian int16 rasters, one sample per scene, in source order
# (rows north->south, columns west->east). The -9999 fill is kept in place.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mpc_landsat_c2_l2sp_st_cdist_cloud_distance_i16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1

python3 "$RECIPE_DIR/scripts/cdist_cog.py" selftest
python3 "$RECIPE_DIR/scripts/build_cdist.py" "$DATA_ROOT" "$RECIPE_DIR"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
