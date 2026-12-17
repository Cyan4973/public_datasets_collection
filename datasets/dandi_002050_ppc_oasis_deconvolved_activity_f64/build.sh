#!/usr/bin/env bash
# Offline: re-check the cached HDF5 layout and chunks, then write one
# little-endian float64 sample per selected Deconvolved column.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dandi_002050_ppc_oasis_deconvolved_activity_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 -I "$RECIPE_DIR/scripts/ppc_deconv.py")
python3 -I "$RECIPE_DIR/scripts/selftest.py"
# meta-plan must resolve fully from local blocks (exit 3 = a block is missing:
# re-run download.sh); it re-checks every structural pin.
"${TOOL[@]}" meta-plan --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"
"${TOOL[@]}" inventory --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"
"${TOOL[@]}" build --data-root "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
