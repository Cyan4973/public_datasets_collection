#!/usr/bin/env bash
# Build raw uint8 feature-code samples (one per Carrington rotation map) from
# the locally downloaded McIntosh Archive Level-3 FITS files. Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_ncei_mcintosh_archive_synoptic_feature_map_u8"
SERIES_ID="feature_code_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"
export PYTHONDONTWRITEBYTECODE=1

[ -f "$DOWNLOAD_DIR/sha256.tsv" ] || { echo "FATAL: $DOWNLOAD_DIR/sha256.tsv missing; run download.sh first" >&2; exit 1; }
rm -rf "$DATA_ROOT/samples/$DATASET_ID" "$DATA_ROOT/index/$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/mcintosh_fits.py" build \
  --sources "$RECIPE_DIR/sources.tsv" \
  --downloads "$DOWNLOAD_DIR" \
  --sha-tsv "$DOWNLOAD_DIR/sha256.tsv" \
  --data-root "$DATA_ROOT" \
  --dataset-id "$DATASET_ID" \
  --series-id "$SERIES_ID"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
