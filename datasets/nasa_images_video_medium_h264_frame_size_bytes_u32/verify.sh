#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DD="$DATA_DIR" ;; *) DD="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_images_video_medium_h264_frame_size_bytes_u32"
export PYTHONDONTWRITEBYTECODE=1
LOG_DIR="$DD/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 "$RECIPE_DIR/scripts/verify.py" "$RECIPE_DIR" "$DD"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
