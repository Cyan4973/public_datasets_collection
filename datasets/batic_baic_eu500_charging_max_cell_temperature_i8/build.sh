#!/usr/bin/env bash
# Extract each local BatICM RAR5 archive with bsdtar (to a file, one pack at a
# time) and emit one int8 max-cell-temperature sample per vehicle pack.
# Uses only files already under $DATA_DIR/downloads.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="batic_baic_eu500_charging_max_cell_temperature_i8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
command -v bsdtar >/dev/null || { echo "FATAL: bsdtar (libarchive, RAR5 support) is required" >&2; exit 1; }
python3 -I "$RECIPE_DIR/scripts/build.py" --repo-root "$REPO_ROOT" --data-dir "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
