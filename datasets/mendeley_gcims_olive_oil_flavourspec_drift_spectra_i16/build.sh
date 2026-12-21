#!/usr/bin/env bash
# Build: decode the 21 selected GC-IMS runs (.mea) from the local zip member
# spans and emit one raw little-endian int16 6939x3150 matrix per run.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mendeley_gcims_olive_oil_flavourspec_drift_spectra_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
SAMPLES_DIR="$DATA_ROOT/samples/$DATASET_ID"
INDEX_DIR="$DATA_ROOT/index/$DATASET_ID"
FILTER_DIR="$DATA_ROOT/filtered/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR" "$INDEX_DIR" "$FILTER_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
export PYTHONDONTWRITEBYTECODE=1 DATA_ROOT DOWNLOAD_DIR SAMPLES_DIR INDEX_DIR FILTER_DIR

echo "[$(date -Is)] build start dataset=$DATASET_ID"
python3 -I -B "$RECIPE_DIR/scripts/selftest.py"
python3 -I -B "$RECIPE_DIR/scripts/gcims_build.py"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
