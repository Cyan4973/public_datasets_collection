#!/usr/bin/env bash
# Build raw little-endian uint16 samples (one stored 1024x1024 DICOM frame per
# sample) from the local frame and header files fetched by download.sh.
# Uses local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="idc_htan_hms_tcycif_rarecyte_channel_frames_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

if [ ! -f "$DOWNLOAD_DIR/frames.sha256" ]; then
  echo "FATAL: $DOWNLOAD_DIR/frames.sha256 missing; run download.sh first" >&2
  exit 1
fi
python3 -I "$RECIPE_DIR/scripts/dicom_sm.py" selftest
python3 -I "$RECIPE_DIR/scripts/recipe.py" build "$RECIPE_DIR/frames.tsv" "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
