#!/usr/bin/env bash
# Local-only build: re-validate the 46 downloaded LAS prefixes and emit one raw
# little-endian int16 sample of the RIEGL 'Reflectance' extra-bytes field
# (record bytes 30-31, 0.01 dB) per scan, in delivered record order.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="arcticdata_mosaic_riegl_vz1000_tls_reflectance_i16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/mosaic_tls.py" self-test
python3 -I "$RECIPE_DIR/scripts/mosaic_tls.py" build \
  --sources "$RECIPE_DIR/sources.tsv" \
  --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
