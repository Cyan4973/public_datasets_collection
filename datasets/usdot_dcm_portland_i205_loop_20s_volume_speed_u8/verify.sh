#!/usr/bin/env bash
# Independently re-derive and check the Portland I-205 detector-day samples
# (local files only): csv-module parse, zoneinfo local-day split, re-implemented
# status/QC rules, byte comparison, index schema, stored-uint8 min/max, sha256,
# non-degeneracy, stray files and manifest totals. --quick skips re-derivation.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usdot_dcm_portland_i205_loop_20s_volume_speed_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1
mkdir -p "$LOG_DIR" "$DATA_ROOT/filtered/$DATASET_ID"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -B -I "$RECIPE_DIR/scripts/selftest.py" "$DATA_ROOT/filtered/$DATASET_ID/selftest"
python3 -B -I "$RECIPE_DIR/scripts/verify.py" "$DATA_ROOT" "$RECIPE_DIR" "$@"
echo "[$(date -Is)] verify done"
