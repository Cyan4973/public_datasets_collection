#!/usr/bin/env bash
# Decode overview IFD 6 (1920x960 Int32, the COG's own AVERAGE overview) of
# each of the 105 pinned monthly L1-NPP-M prefixes from local files only, crop
# the edge-tile padding, and emit one raw little-endian int32 sample per month
# plus the sample index. Nodata -9999 is kept in place.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fao_wapor3_l1_monthly_npp_codes_i32"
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
python3 -I "$RECIPE_DIR/scripts/wapor_cog.py" selftest
python3 -I "$RECIPE_DIR/scripts/wapor_cog.py" build "$RECIPE_DIR/sources.tsv" "$DOWNLOAD_DIR" "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
