#!/usr/bin/env bash
# Build cxidb_185_euxfel_agipd1m_raw_analog_adc_u16 from local files only.
# Runs the synthetic HDF5 self-test, then re-resolves every pinned frame from the
# fetched header/B-tree ranges (h5lite over a sparse RangeView), cross-checks the
# chunk address and cellId/trainId/pulseId against scripts/pins.tsv, and writes
# each frame's analog plane (512x128 little-endian uint16) as one sample.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="cxidb_185_euxfel_agipd1m_raw_analog_adc_u16"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/selftest_agipd.py"
python3 -I "$RECIPE_DIR/scripts/agipd185.py" check-all "$DATA_ROOT/downloads/$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/agipd185.py" build "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
