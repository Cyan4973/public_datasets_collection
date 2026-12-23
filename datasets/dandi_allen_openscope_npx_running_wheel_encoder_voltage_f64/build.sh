#!/usr/bin/env bash
# Emit each session's cached running-wheel signal-voltage float64 span as one sample (bytes unchanged).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dandi_allen_openscope_npx_running_wheel_encoder_voltage_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

export PYTHONDONTWRITEBYTECODE=1
python3 "$RECIPE_DIR/scripts/selftest.py"
# Re-derive the plan from the cached metadata blocks only (no network): this
# re-checks every structural pin before any sample is written.
python3 "$RECIPE_DIR/scripts/wheel.py" check-metadata \
  --download-dir "$DATA_ROOT/downloads/$DATASET_ID" --recipe-dir "$RECIPE_DIR"
python3 "$RECIPE_DIR/scripts/wheel.py" meta-plan \
  --download-dir "$DATA_ROOT/downloads/$DATASET_ID" --recipe-dir "$RECIPE_DIR" \
  || { echo "ERROR: cached metadata incomplete; rerun download.sh" >&2; exit 1; }
python3 "$RECIPE_DIR/scripts/wheel.py" build --data-root "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
