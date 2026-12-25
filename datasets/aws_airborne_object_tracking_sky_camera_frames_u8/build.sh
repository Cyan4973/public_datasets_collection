#!/usr/bin/env bash
# Decode the 72 pinned AOT frames from local files (no network) into one raw
# uint8 2448x2048 sample per frame, plus the sample index.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="aws_airborne_object_tracking_sky_camera_frames_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

if [ ! -s "$DOWNLOAD_DIR/registry/airborne-object-tracking.yaml" ]; then
  echo "FATAL: missing registry YAML; run download.sh first" >&2
  exit 1
fi

python3 -I "$RECIPE_DIR/scripts/selftest.py"
python3 -I "$RECIPE_DIR/scripts/aot.py" check-license "$DOWNLOAD_DIR/registry/airborne-object-tracking.yaml"
python3 -I "$RECIPE_DIR/scripts/aot.py" build "$DATA_ROOT" "$RECIPE_DIR/selection.tsv"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
