#!/usr/bin/env bash
# Offline: re-check the cached AVI headers / idx1 / frame chunks against the
# pins, then write one raw uint8 1280x1024 frame (as stored, bottom-up rows)
# per kept frame and the sample index.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_dfl_hsmv_sca_casa_sperm_microscopy_frames_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 -I -B "$RECIPE_DIR/scripts/hsmv_avi.py")
python3 -I -B "$RECIPE_DIR/scripts/selftest.py"
"${TOOL[@]}" plan --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"
"${TOOL[@]}" inventory --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"
"${TOOL[@]}" build --data-root "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
