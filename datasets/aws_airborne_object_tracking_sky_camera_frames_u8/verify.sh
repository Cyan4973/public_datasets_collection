#!/usr/bin/env bash
# Independently re-derive every AOT frame sample from the local PNGs and check
# the index, statistics, degeneracy policy, sample directory and manifest.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="aws_airborne_object_tracking_sky_camera_frames_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/selftest.py"
python3 -I "$RECIPE_DIR/scripts/aot.py" check-license "$DATA_ROOT/downloads/$DATASET_ID/registry/airborne-object-tracking.yaml"
python3 -I "$RECIPE_DIR/scripts/aot_verify.py" "$DATA_ROOT" "$RECIPE_DIR"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
