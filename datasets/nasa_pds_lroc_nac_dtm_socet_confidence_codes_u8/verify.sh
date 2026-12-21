#!/usr/bin/env bash
# Verify: independently re-slices every source image with a second (regex-only) PDS3 label
# parser and requires byte equality with each emitted sample; re-checks source size + md5,
# index fields, the code table {0,1,2,3,4,10..15}, the code-0 (< 0.65) and dominant-code
# (< 0.80) screens, >= 4 distinct codes, no duplicate rasters, and manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pds_lroc_nac_dtm_socet_confidence_codes_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/lroc_conf.py" selftest
python3 -I "$RECIPE_DIR/scripts/lroc_conf.py" verify --data-root "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
