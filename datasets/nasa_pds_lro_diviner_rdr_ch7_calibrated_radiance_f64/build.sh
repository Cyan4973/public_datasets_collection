#!/usr/bin/env bash
# Build: stream the 96 local Diviner RDR zips and emit one little-endian
# float64 sample per 10-minute table (channel-7 calibrated radiance of the
# lunar nadir soundings, stored record order), plus the sample index.
# Local files only.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pds_lro_diviner_rdr_ch7_calibrated_radiance_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/diviner_rdr.py" self-test
python3 -I "$RECIPE_DIR/scripts/diviner_rdr.py" check-fmt --fmt "$DOWNLOAD_DIR/dlre_rdr.fmt"
rm -rf "$DATA_ROOT/samples/$DATASET_ID" "$DATA_ROOT/index/$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/diviner_rdr.py" build \
  --sources "$RECIPE_DIR/sources.tsv" \
  --download-dir "$DOWNLOAD_DIR" \
  --data-root "$DATA_ROOT" \
  --dataset-id "$DATASET_ID"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
