#!/usr/bin/env bash
# Decode the pinned GLORIA quadrangle GeoTIFFs (local zips only) into raw
# uint8 row-major samples plus index/<id>/samples.jsonl.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="usgs_ofr2010_1332_gloria_sidescan_mosaic_backscatter_u8"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_dir=$DATA_DIR"

[[ -s "$DATA_DIR/downloads/$DATASET_ID/download_manifest.tsv" ]] || {
  echo "missing download_manifest.tsv; run download.sh first" >&2
  exit 1
}
python3 -I -B "$RECIPE_DIR/scripts/build_gloria.py" build "$RECIPE_DIR" "$DATA_DIR"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
