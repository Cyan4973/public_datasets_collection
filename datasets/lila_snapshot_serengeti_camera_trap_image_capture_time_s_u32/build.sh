#!/usr/bin/env bash
# Build one little-endian uint32 sample per Snapshot Serengeti camera site x season
# (per-image capture time, whole seconds of the naive camera clock via calendar.timegm,
# camera counter order) from the local combined S1-11 v2.1 JSON zip. No network.
# Runs the synthetic self-test first.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="lila_snapshot_serengeti_camera_trap_image_capture_time_s_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/serengeti_times.py" selftest
python3 -I "$RECIPE_DIR/scripts/serengeti_times.py" build --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
