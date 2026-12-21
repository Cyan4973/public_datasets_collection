#!/usr/bin/env bash
# Build: decode the 10 FIELD_n .tab members of the local bbjtjrsxvx-3.zip and
# emit, per field session, one raw uint8 trace of the J1939 SPN 513 actual
# engine percent torque code and one of the SPN 100 engine oil pressure code.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mendeley_tumosan_81110_tractor_j1939_engine_torque_oilpress_coolant_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
SAMPLES_DIR="$DATA_ROOT/samples/$DATASET_ID"
INDEX_DIR="$DATA_ROOT/index/$DATASET_ID"
FILTER_DIR="$DATA_ROOT/filtered/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR" "$INDEX_DIR" "$FILTER_DIR" "$SAMPLES_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
export PYTHONDONTWRITEBYTECODE=1 DATA_ROOT DOWNLOAD_DIR SAMPLES_DIR INDEX_DIR FILTER_DIR RECIPE_DIR

echo "[$(date -Is)] build start dataset=$DATASET_ID"
python3 -I -B "$RECIPE_DIR/scripts/selftest.py"
python3 -I -B "$RECIPE_DIR/scripts/tumosan_build.py"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
