#!/usr/bin/env bash
# Build: parse the pinned local .bt1 files, apply the pinned selection rule
# (RAW, NEUT monitor preset, 32 detectors, Cu311 monochromator, >= 1000
# values, no count above 65535, not all zero, first copy of each payload) and
# emit one detector-major little-endian uint16 sample per kept scan.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="ncnr_bt1_powder_diffraction_counts_u16"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/bt1_recipe.py" build \
  --sources "$RECIPE_DIR/sources.tsv" --repo-root "$REPO_ROOT" --data-dir "$DATA_DIR"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
