#!/usr/bin/env bash
# Build the NOAA GDP hourly drifter lat/lon float32 samples (one per GPS drifter
# trajectory) from local files only.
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
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

DL="$DATA_ROOT/downloads/$DATASET_ID"
[ -s "$DL/validated.json" ] || { echo "FATAL: downloads incomplete; run download.sh" >&2; exit 1; }
# synthetic decoder self-test + two real chunks (header nbytes/blocksize, split streams)
python3 -I "$RECIPE_DIR/scripts/selftest_decoder.py" "$DL/zarr/lat/300" "$DL/zarr/lat/450"
python3 -I "$RECIPE_DIR/scripts/validate_download.py" "$RECIPE_DIR/resources.tsv" "$DL"
python3 -I "$RECIPE_DIR/scripts/build.py" "$DATA_ROOT" "$RECIPE_DIR"
echo "[$(date -Is)] build done"
