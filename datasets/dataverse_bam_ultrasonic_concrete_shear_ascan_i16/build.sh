#!/usr/bin/env bash
# Decode the three pinned shear-wave Rot00 NPY cubes (float64-stored 16-bit
# DAQ codes), drop the zero padding, check every value is an exact int16, and
# write one int16 sample per measured Y line (187 A-scans x 4000 codes).
# Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dataverse_bam_ultrasonic_concrete_shear_ascan_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/us_npy.py" selftest
python3 -I "$RECIPE_DIR/scripts/us_npy.py" build \
  "$RECIPE_DIR/sources.tsv" "$DOWNLOAD_DIR" "$DATA_ROOT" "$DATASET_ID"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
