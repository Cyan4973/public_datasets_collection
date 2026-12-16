#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usgs_bbs_fifty_stop_bird_counts_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
ZIP="$DATA_ROOT/downloads/$DATASET_ID/50-StopData.zip"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
[ -s "$ZIP" ] || { echo "FATAL: missing $ZIP; run download.sh first" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/build_bbs.py" --zip "$ZIP" --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
