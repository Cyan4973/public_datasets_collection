#!/usr/bin/env bash
# Build one uint8 sample (integer Wh per 3-minute interval) per kept CEEW
# meter-year from the six downloaded district-year CSVs. Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dataverse_ceew_up_smart_meter_3min_energy_wh_u8"
SERIES_ID="ceew_meter_interval_energy_wh_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/ceew_meter.py" selftest
python3 -I "$RECIPE_DIR/scripts/ceew_meter.py" check-metadata \
  "$DOWNLOAD_DIR/dataset.json" "$RECIPE_DIR/sources.tsv"
python3 -I "$RECIPE_DIR/scripts/ceew_meter.py" build \
  "$RECIPE_DIR/sources.tsv" "$DOWNLOAD_DIR" "$DATA_ROOT" "$DATASET_ID" "$SERIES_ID"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
