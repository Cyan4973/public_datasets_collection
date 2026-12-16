#!/usr/bin/env bash
# Build 69 raw little-endian int16 back-pnCCD frames (1024x1024 = top half
# rows 0-511 then bottom half rows 512-1023) from the locally downloaded
# CXIDB ID 13 amo15010 tar prefixes. Local files only.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="cxidb_13_lcls_amo_pnccd_spi_frames_i16"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/cxidb13.py"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

if [[ ! -d "$DOWNLOAD_DIR" ]]; then
  echo "ERROR: $DOWNLOAD_DIR missing; run download.sh first" >&2
  exit 1
fi
python3 -I "$PY" selftest
python3 -I "$PY" check-license "$DOWNLOAD_DIR/id-13.html"
python3 -I "$PY" build --download-dir "$DOWNLOAD_DIR" --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
