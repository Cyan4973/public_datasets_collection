#!/usr/bin/env bash
# Build one little-endian uint16 sample per pinned core (its 12 s / 10 kV /
# 1200 uA / F1 run: spectra x 2048 channels, down-core order) from the
# downloaded central directories and run spans only (scripts/xrf_build.py).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="pangaea_awi_avaatech_xrf_core_scanner_10kv_spectra_u16"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

if [ ! -s "$DATA_ROOT/downloads/$DATASET_ID/sha256.tsv" ]; then
  echo "FATAL: no completed download (downloads/$DATASET_ID/sha256.tsv); run download.sh first" >&2
  exit 1
fi
python3 -I "$RECIPE_DIR/scripts/xrf_build.py" selftest
python3 -I "$RECIPE_DIR/scripts/xrf_build.py" build "$DATA_ROOT" "$RECIPE_DIR"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
