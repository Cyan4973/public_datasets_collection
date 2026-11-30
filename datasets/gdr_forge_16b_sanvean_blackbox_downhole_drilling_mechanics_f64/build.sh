#!/usr/bin/env bash
# Decode the selected BBHF channels from each bit-run CSV member of the local
# GDR 1561 OUTPUT DATA zip (local files only) and emit one little-endian
# float64 sample per (bit run, channel) plus the sample index.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="gdr_forge_16b_sanvean_blackbox_downhole_drilling_mechanics_f64"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
ZIP_PATH="$DATA_ROOT/downloads/$DATASET_ID/Sanvean_Data_with_Black_Box_OUTPUT_DATA.zip"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
[[ -f "$ZIP_PATH" ]] || { echo "missing $ZIP_PATH; run download.sh first" >&2; exit 1; }
python3 -I "$RECIPE_DIR/scripts/forge_bbhf.py" selftest
python3 -I "$RECIPE_DIR/scripts/forge_bbhf.py" preflight --zip "$ZIP_PATH"
python3 -I "$RECIPE_DIR/scripts/forge_bbhf.py" build --zip "$ZIP_PATH" --data-root "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
