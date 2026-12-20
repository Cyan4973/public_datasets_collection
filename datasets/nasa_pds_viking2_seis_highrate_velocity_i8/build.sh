#!/usr/bin/env bash
# Emit one int8 sample per contiguous high-rate acquisition session from the
# local Viking Lander 2 high-rate X-axis CSV (local files only).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pds_viking2_seis_highrate_velocity_i8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"
f="$DOWNLOAD_DIR/vpds_high_xdat.csv"
[[ -s "$f" ]] || { echo "missing $f; run download.sh first" >&2; exit 1; }
python3 -I "$RECIPE_DIR/scripts/viking_high.py" build --data-dir "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
