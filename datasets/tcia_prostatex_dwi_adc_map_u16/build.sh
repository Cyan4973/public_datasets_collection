#!/usr/bin/env bash
# Build one little-endian uint16 ADC volume per pinned PROSTATEx series from
# the local getImage zips (no network access).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="tcia_prostatex_dwi_adc_map_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

test -s "$DATA_ROOT/downloads/$DATASET_ID/download_inventory.json" || {
  echo "FATAL: run download.sh first (download_inventory.json missing)" >&2
  exit 1
}
python3 -I "$RECIPE_DIR/scripts/adc_dicom.py" selftest
python3 -I "$RECIPE_DIR/scripts/adc_dicom.py" build --pins "$RECIPE_DIR/pinned_series.tsv" --data-dir "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
