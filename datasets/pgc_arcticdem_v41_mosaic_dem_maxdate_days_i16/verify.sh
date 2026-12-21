#!/usr/bin/env bash
# Verify: local files only. Re-runs the decoder self-test, then re-derives
# every sample from its pinned source COG (size, S3 md5 ETag and the SHA-256
# from download_plan.tsv checked), requires byte equality with the emitted
# raster, cross-checks 12 tiles per image (all four corner/edge tiles
# included) with the independent bit-serial LZW decoder, recounts zeros,
# negatives, min and max with struct.iter_unpack, compares the valid fraction
# against PGC's pinned density.txt and the dates against the pinned STAC
# end_datetime (epoch check), and re-checks the index fields, manifest totals
# and the non-degeneracy rules (scripts/arcticdem_maxdate.py verify).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="pgc_arcticdem_v41_mosaic_dem_maxdate_days_i16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/arcticdem_maxdate.py" selftest
python3 -I "$RECIPE_DIR/scripts/arcticdem_maxdate.py" verify --data-dir "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
