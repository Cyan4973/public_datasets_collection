#!/usr/bin/env bash
# Verify cxidb_217_lcls_cxi_cspad_raw_waxs_frames_i16 independently of the build
# decode path: re-run the synthetic self-test, then scripts/verify_frames.py
# re-locates DetAllType with its own minimal HDF5 walk, re-derives every shot by
# byte-strided slicing of the raw file, byte-compares each sample, re-applies the
# 14-bit and degeneracy rules, and checks the index, scope and manifest totals.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="cxidb_217_lcls_cxi_cspad_raw_waxs_frames_i16"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/selftest.py"
python3 -I "$RECIPE_DIR/scripts/verify_frames.py" "$DATA_ROOT"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
