#!/usr/bin/env bash
# Build the weizmann-sampl focused-transmit RF chunks from local files only:
# decode each downloaded raw_data chunk (blosc: zstd CLI + pure-Python
# bit-unshuffle) to exactly 4,177,920 int16 values (15 transmits x 2176 axial
# samples x 128 elements) and write it verbatim as little-endian int16, in
# the stored (transmit, axial, element) order. No demodulation, decimation,
# beamforming or reordering. See README.md and scripts/build_samples.py.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="hf_openhrf_weizmann_thyroid_focused_rf_i16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
command -v zstd >/dev/null || { echo "FATAL: zstd not found" >&2; exit 1; }
[ -s "$DATA_ROOT/downloads/$DATASET_ID/plan.tsv" ] || { echo "FATAL: run download.sh first" >&2; exit 1; }
python3 -I -B "$RECIPE_DIR/scripts/selftest.py"
python3 -I -B "$RECIPE_DIR/scripts/build_samples.py" "$RECIPE_DIR" "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
