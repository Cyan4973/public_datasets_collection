#!/usr/bin/env bash
# Independently re-derive and check the NOAA GDP hourly drifter lat/lon float32 samples.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_gdp_hourly_drifter_trajectory_lat_f32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

DL="$DATA_ROOT/downloads/$DATASET_ID"
[ -s "$DL/validated.json" ] || { echo "FATAL: downloads incomplete; run download.sh" >&2; exit 1; }
python3 -I "$RECIPE_DIR/scripts/selftest_decoder.py" "$DL/zarr/lat/300" "$DL/zarr/lat/450"
python3 -I "$RECIPE_DIR/scripts/verify.py" "$DATA_ROOT" "$RECIPE_DIR"
echo "[$(date -Is)] verify done"
