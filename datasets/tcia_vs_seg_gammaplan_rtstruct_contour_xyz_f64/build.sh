#!/usr/bin/env bash
# Emit one float64 LE interleaved-xyz ContourData sample per pinned RTSTRUCT.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="tcia_vs_seg_gammaplan_rtstruct_contour_xyz_f64"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 "$RECIPE_DIR/scripts/rtstruct_dicom.py" selftest
python3 "$RECIPE_DIR/scripts/build_samples.py" \
  --pins "$RECIPE_DIR/pinned_series.tsv" \
  --zip-dir "$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID/zips" \
  --data-root "$REPO_ROOT/$DATA_DIR"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
