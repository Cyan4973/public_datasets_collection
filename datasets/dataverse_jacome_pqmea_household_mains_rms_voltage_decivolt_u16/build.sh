#!/usr/bin/env bash
# Build one uint16 decivolt sample per PQMEA sensor deployment (id + MAC)
# from the downloaded householdvoltage.csv. Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dataverse_jacome_pqmea_household_mains_rms_voltage_decivolt_u16"
SERIES_ID="pqmea_household_mains_rms_voltage_decivolt_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/pqmea_voltage.py"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$TOOL" selftest
python3 -I "$TOOL" check-metadata "$DOWNLOAD_DIR/dataset.json"
python3 -I "$TOOL" check-file "$DOWNLOAD_DIR/householdvoltage.csv"
python3 -I "$TOOL" build "$DOWNLOAD_DIR/householdvoltage.csv" "$DATA_ROOT" "$DATASET_ID" "$SERIES_ID"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
