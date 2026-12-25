#!/usr/bin/env bash
# Build one little-endian float64 sample per pinned hour from the local o3
# blocks: drop -99999 fill and NaN, keep stored time order, skip hours with
# fewer than 90% valid values. Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="arcticdata_mosaic_polarstern_fast_ozone_chemiluminescence_mixing_ratio_f64"
SERIES_ID="o3_10hz_f64"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

[ -s "$DL/download_manifest.tsv" ] || { echo "FATAL: run download.sh first ($DL/download_manifest.tsv missing)" >&2; exit 1; }
python3 -I "$RECIPE_DIR/scripts/o3_tool.py" self-test
python3 -I "$RECIPE_DIR/scripts/o3_tool.py" build --hours "$RECIPE_DIR/hours.tsv" --downloads "$DL" \
  --data-dir "$DATA_ROOT" --dataset-id "$DATASET_ID" --series-id "$SERIES_ID"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
