#!/usr/bin/env bash
# Recover the native 8-bit digitizer codes of the BAM impact-echo A-scans of
# both specimens (declared 16.53 mV/code range) as one int8 sample per grid
# point, one series per specimen; off-gain records are excluded. Local only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dataverse_bam_impact_echo_concrete_waveforms_i8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/ie_npy.py" selftest
python3 -I "$RECIPE_DIR/scripts/ie_npy.py" build \
  "$RECIPE_DIR/sources.tsv" "$DOWNLOAD_DIR" "$DATA_ROOT" "$DATASET_ID"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
