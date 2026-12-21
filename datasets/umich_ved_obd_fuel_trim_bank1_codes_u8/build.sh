#!/usr/bin/env bash
# Stream the local VED 7z archives through bsdtar and emit one uint8 sample per
# (fuel-trim series, VehId). Uses only files already under $DATA_DIR/downloads.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="umich_ved_obd_fuel_trim_bank1_codes_u8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
command -v bsdtar >/dev/null || { echo "FATAL: bsdtar (libarchive) is required to stream the 7z members" >&2; exit 1; }
python3 -I "$RECIPE_DIR/scripts/build.py" --repo-root "$REPO_ROOT" --data-dir "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
