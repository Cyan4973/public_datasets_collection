#!/usr/bin/env bash
# Decode the pinned TA VM1 station-years (local files only) into one
# little-endian signed int8 sample per kept station-year plus the sample index.
set -euo pipefail

DATASET_ID="earthscope_ta_q330_sts2_mass_position_vm1_i8"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/ta_vm1_mseed.py" selftest
python3 -I "$RECIPE_DIR/scripts/ta_vm1_mseed.py" build \
  --selection "$RECIPE_DIR/selection.tsv" \
  --bhz-listing "$DL_DIR/ta_bhz_2013_channels.txt" \
  --vm1-listing "$DL_DIR/ta_vm1_2013_channels.txt" \
  --downloads "$DL_DIR/mseed" \
  --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
