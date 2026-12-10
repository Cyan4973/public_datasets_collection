#!/usr/bin/env bash
# Decode chunk 0 (events 0-2087) of the PILArNet-M val `point` dataset from the
# local byte ranges and write, per event, four per-field float32 samples (dE, time, electrons, dx).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_pilarnet_m_lartpc_point_records_f32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/selftest_h5vlen.py"
python3 -I -B "$RECIPE_DIR/scripts/pilarnet.py" build --repo-root "$REPO_ROOT" --data-dir "$DATA_DIR"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
