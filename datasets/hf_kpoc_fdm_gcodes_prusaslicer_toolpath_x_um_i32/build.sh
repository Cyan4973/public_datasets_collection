#!/usr/bin/env bash
# Build one raw little-endian int32 sample per selected PrusaSlicer G-code:
# the X target (integer micrometres) of every absolute-mode G0/G1 move, in
# program order. Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_kpoc_fdm_gcodes_prusaslicer_toolpath_x_um_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

if [ ! -d "$DOWNLOAD_DIR/gcode" ]; then
  echo "FATAL: missing $DOWNLOAD_DIR/gcode; run download.sh first" >&2
  exit 1
fi
python3 "$RECIPE_DIR/scripts/fdm_tool.py" final-check --selection "$RECIPE_DIR/selection.tsv" \
  --out-dir "$DOWNLOAD_DIR/gcode"
python3 "$RECIPE_DIR/scripts/build_samples.py" \
  --selection "$RECIPE_DIR/selection.tsv" \
  --gcode-dir "$DOWNLOAD_DIR/gcode" \
  --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
