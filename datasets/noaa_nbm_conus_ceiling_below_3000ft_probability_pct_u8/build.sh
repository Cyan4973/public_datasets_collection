#!/usr/bin/env bash
# Decode the downloaded NBM v4.2 ceiling-probability GRIB2 messages (local files only)
# into one uint8 integer-percent field per message, plus the sample index.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_nbm_conus_ceiling_below_3000ft_probability_pct_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/nbm_ceil_grib2.py" selftest
python3 -I "$RECIPE_DIR/scripts/nbm_ceil_grib2.py" build "$DATA_ROOT" "$DATASET_ID" "$RECIPE_DIR/scripts/plan.tsv"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
