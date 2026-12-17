#!/usr/bin/env bash
# verify for ibl_bwm_npx1_ap_raw_chunk_i16: local files only (see README.md).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ibl_bwm_npx1_ap_raw_chunk_i16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/ibl_ap.py" selftest
python3 -I "$RECIPE_DIR/scripts/ibl_ap.py" verify --sources "$RECIPE_DIR/sources.tsv" \
  --repo-root "$REPO_ROOT" --data-dir "$DATA_DIR" \
  --expect-samples 22 --expect-bytes 506880000

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
