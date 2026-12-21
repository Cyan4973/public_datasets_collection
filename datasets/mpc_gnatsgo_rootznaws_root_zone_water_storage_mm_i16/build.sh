#!/usr/bin/env bash
# Decode IFD 3 (2048x2048 int16, the COG's own published 80 m overview) of each
# of the 50 pinned rootznaws tiles from local files only, re-check the stride-8
# native-value property against the downloaded IFD-0 tile, and emit one raw
# little-endian int16 sample per tile plus the sample index.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mpc_gnatsgo_rootznaws_root_zone_water_storage_mm_i16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
mkdir -p "$LOG_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1

if [ ! -s "$DOWNLOAD_DIR/download_receipts.tsv" ] || ! cmp -s "$RECIPE_DIR/sources.tsv" "$DOWNLOAD_DIR/sources.tsv"; then
  echo "FATAL: run download.sh first (missing receipts or plan differs from the downloaded one)" >&2
  exit 1
fi
python3 -I "$RECIPE_DIR/scripts/gnatsgo_cog.py" selftest
python3 -I "$RECIPE_DIR/scripts/build_samples.py" "$RECIPE_DIR/sources.tsv" "$DOWNLOAD_DIR" "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
