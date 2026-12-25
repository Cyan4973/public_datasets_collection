#!/usr/bin/env bash
# Emit each kept segment's /acquisition/ABPTrace/data float64 span unchanged, one sample per
# segment file (TCDtrace is validated structurally but not emitted: zlsim-redundant).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dandi_002055_cpb_arterial_pressure_tcd_velocity_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

export PYTHONDONTWRITEBYTECODE=1
python3 "$RECIPE_DIR/scripts/cpb_selftest.py"
# Local files only: re-check the cached license/listing against segments.tsv, then decode,
# re-hash every file against its pinned sha2-256 and build.
python3 "$RECIPE_DIR/scripts/cpb.py" check-metadata \
  --download-dir "$DATA_ROOT/downloads/$DATASET_ID" --recipe-dir "$RECIPE_DIR"
python3 "$RECIPE_DIR/scripts/cpb.py" build --data-root "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
