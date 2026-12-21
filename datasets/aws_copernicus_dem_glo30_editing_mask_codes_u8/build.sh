#!/usr/bin/env bash
# Build: local files only. Runs the decoder self-test, then decodes IFD 0
# (full resolution) of each pinned local EDM COG (size + MD5 re-checked) into
# one raw row-major uint8 raster per 1x1-degree tile, plus the sample index
# and filtered/<id>/ingest_stats.json (scripts/edm_cog.py build).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="aws_copernicus_dem_glo30_editing_mask_codes_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

[[ -f "$DATA_ROOT/downloads/$DATASET_ID/download_plan.tsv" ]] \
  || { echo "download_plan.tsv missing: run download.sh first" >&2; exit 1; }
python3 -I "$RECIPE_DIR/scripts/edm_cog.py" selftest
python3 -I "$RECIPE_DIR/scripts/edm_cog.py" build --data-dir "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
