#!/usr/bin/env bash
# Decode the pinned DWD ICON global HTOP_DC / HBAS_CON GRIB2 files listed in
# downloads/<id>/sources.tsv (local files only) into one uint16 packed-code field per file,
# in native ICON cell order, plus the sample index and per-field code statistics.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dwd_icon_global_nwp_convection_level_heights_codes_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
[[ -s "$DATA_ROOT/downloads/$DATASET_ID/sources.tsv" ]] || { echo "missing sources.tsv: run download.sh first" >&2; exit 1; }
python3 -I -B "$RECIPE_DIR/scripts/icon_conv.py" selftest
python3 -I -B "$RECIPE_DIR/scripts/icon_conv.py" build "$DATA_ROOT" "$DATASET_ID"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
