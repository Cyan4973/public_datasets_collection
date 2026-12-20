#!/usr/bin/env bash
# Verify: local files only. Re-runs the self-test, re-checks archive SHA-256s,
# re-decodes every CHM strip with an independent row-by-row TIFF reader,
# re-applies the quality rule and the even 4-per-campaign selection, requires
# byte equality of every emitted sample with the re-decode, recomputes NaN /
# zero / distinct counts and min/max in the float domain from the stored
# float32 values (NaN ignored for min/max), rejects degenerate samples
# (dominant value >= 80%, < 10,000 finite non-zero values, < 100 distinct
# heights), duplicates and stray files, and checks manifest totals
# (scripts/gliht_chm.py verify).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_gliht_lidar_canopy_height_model_f32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/gliht_chm.py" selftest
python3 -I "$RECIPE_DIR/scripts/gliht_chm.py" verify --data-dir "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
