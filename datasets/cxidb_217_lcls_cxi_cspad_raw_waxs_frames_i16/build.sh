#!/usr/bin/env bash
# Build cxidb_217_lcls_cxi_cspad_raw_waxs_frames_i16 from local files only:
# synthetic self-test, then one little-endian int16 sample per XFEL shot
# (full CSPAD frame, 32x185x388 = 2,296,960 raw ADC values) de-interleaved with
# stride N from each pinned file's DetAllType, plus the sample index and a
# near-duplicate report (filtered/<id>/build_summary.json).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="cxidb_217_lcls_cxi_cspad_raw_waxs_frames_i16"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/selftest.py"
python3 -I "$RECIPE_DIR/scripts/cspad217.py" build "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
