#!/usr/bin/env bash
# Build float64 samples (force, torque, robot angles; one sample per trial and
# series) from the locally downloaded trial workbooks. Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dataverse_mst_phri_robot_handle_force_torque_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
TOOL="$RECIPE_DIR/scripts/phri_xlsx.py"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$TOOL" selftest
python3 -I "$TOOL" check-metadata "$DATA_ROOT/downloads/$DATASET_ID/dataset_version_1.0.json" "$SOURCES"

rm -rf "$DATA_ROOT/samples/$DATASET_ID" "$DATA_ROOT/index/$DATASET_ID" "$DATA_ROOT/filtered/$DATASET_ID"
python3 -I "$TOOL" build "$DATA_ROOT" "$SOURCES"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
