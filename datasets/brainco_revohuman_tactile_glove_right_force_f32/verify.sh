#!/usr/bin/env bash
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="brainco_revohuman_tactile_glove_right_force_f32"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I -B -c 'import sys; assert sys.version_info >= (3, 14); from compression import zstd' || {
  echo "FATAL needs_tooling: Python 3.14+ with stdlib compression.zstd is required" >&2
  exit 1
}
python3 -I -B "$RECIPE_DIR/scripts/verify_samples.py" "$RECIPE_DIR" "$DATA_DIR"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
