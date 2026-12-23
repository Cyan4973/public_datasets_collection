#!/usr/bin/env bash
# Build one little-endian float64 dose sample per OpenKBP patient from local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="github_openkbp_hn_imrt_dose_gy_f64"
SERIES_ID="openkbp_hn_imrt_dose_gy_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/openkbp_dose.py" build \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --list "$RECIPE_DIR/scripts/dose_files.tsv" \
  --data-root "$DATA_ROOT" \
  --dataset-id "$DATASET_ID" \
  --series-id "$SERIES_ID"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
