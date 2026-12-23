#!/usr/bin/env bash
# Build raw little-endian uint16 samples (one HTAN-WUSTL IMC Histone H3
# ion-count image per ROI) from the local DICOM objects fetched by download.sh.
# Uses local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="idc_htan_wustl_imc_marker_ion_counts_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

if [ ! -d "$DATA_ROOT/downloads/$DATASET_ID/instances" ]; then
  echo "FATAL: $DATA_ROOT/downloads/$DATASET_ID/instances missing; run download.sh first" >&2
  exit 1
fi
python3 -I "$RECIPE_DIR/scripts/dicom_imc.py" selftest
python3 -I "$RECIPE_DIR/scripts/recipe.py" build "$RECIPE_DIR/instances.tsv" "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
