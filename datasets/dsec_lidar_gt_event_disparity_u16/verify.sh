#!/usr/bin/env bash
# Re-decode every downloaded DSEC disparity_event PNG member and byte-compare it
# with the emitted sample; check index, manifest counts and degeneracy rules.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="dsec_lidar_gt_event_disparity_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"
export DATA_ROOT
python3 -I "$RECIPE_DIR/scripts/verify_samples.py" "$RECIPE_DIR"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
