#!/usr/bin/env bash
# Build one int8 sample per complete <measID>_<phase>.bin.gz member found in the
# 16 downloaded part prefixes. Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dataverse_vsb_covered_conductor_pd_signals_i8"
SERIES_ID="vsb_pd_line_voltage_i8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PREFIX_BYTES=10000000

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/vsb_tar.py" selftest
python3 -I "$RECIPE_DIR/scripts/vsb_tar.py" build \
  "$RECIPE_DIR/sources.tsv" "$DOWNLOAD_DIR/prefixes" "$DOWNLOAD_DIR/feature_vector.csv" \
  "$DATA_ROOT" "$DATASET_ID" "$SERIES_ID" "$PREFIX_BYTES" "$RECIPE_DIR/members.sha256.tsv"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
