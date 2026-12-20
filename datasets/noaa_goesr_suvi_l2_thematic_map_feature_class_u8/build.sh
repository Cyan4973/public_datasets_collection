#!/usr/bin/env bash
# Build raw uint8 thematic-class samples (one per SUVI L2 thematic map, native
# 1280x1280 row-major order) from the locally downloaded FITS files. Local
# files only. EMPTY/DEGRADED maps and degenerate maps (one code >= 95% or < 3
# codes) are skipped and listed in index/<id>/skipped.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_goesr_suvi_l2_thematic_map_feature_class_u8"
SERIES_ID="thematic_class_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"
export PYTHONDONTWRITEBYTECODE=1

[ -d "$DOWNLOAD_DIR/fits" ] || { echo "FATAL: $DOWNLOAD_DIR/fits missing; run download.sh first" >&2; exit 1; }
rm -rf "$DATA_ROOT/samples/$DATASET_ID" "$DATA_ROOT/index/$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/suvi_fits.py" build \
  --sources "$RECIPE_DIR/sources.tsv" \
  --downloads "$DOWNLOAD_DIR" \
  --data-root "$DATA_ROOT" \
  --dataset-id "$DATASET_ID" \
  --series-id "$SERIES_ID"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
