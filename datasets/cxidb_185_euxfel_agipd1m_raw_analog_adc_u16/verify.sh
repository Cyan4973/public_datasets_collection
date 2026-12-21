#!/usr/bin/env bash
# Verify cxidb_185_euxfel_agipd1m_raw_analog_adc_u16 independently of the build path:
# re-run the synthetic self-test, then scripts/verify_frames.py re-derives every frame
# offset and cellId/trainId/pulseId straight from the fetched B-tree leaf bytes, byte-
# compares each sample with its fetched analog plane, re-applies the frame rules, and
# checks the index, scope and manifest totals.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="cxidb_185_euxfel_agipd1m_raw_analog_adc_u16"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/selftest_agipd.py"
python3 -I "$RECIPE_DIR/scripts/verify_frames.py" "$DATA_ROOT"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
