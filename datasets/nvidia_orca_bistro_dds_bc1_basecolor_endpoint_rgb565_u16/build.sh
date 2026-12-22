#!/usr/bin/env bash
# Decode the locally fetched Bistro BC1 BaseColor members into two LE uint16
# series per kept texture: the color0 plane and the color1 plane of the
# top-mip blocks (raster order).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nvidia_orca_bistro_dds_bc1_basecolor_endpoint_rgb565_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

for f in "$DOWNLOAD_DIR/plan.json" "$DOWNLOAD_DIR/zip_tail.bin" "$DOWNLOAD_DIR/LICENSE.txt"; do
  [ -s "$f" ] || { echo "FATAL: missing $f; run download.sh first" >&2; exit 1; }
done

python3 -I "$RECIPE_DIR/scripts/bistro_dds.py" selftest
python3 -I "$RECIPE_DIR/scripts/bistro_dds.py" build \
  --plan "$DOWNLOAD_DIR/plan.json" \
  --members-dir "$DOWNLOAD_DIR/members" \
  --samples-dir "$DATA_ROOT/samples/$DATASET_ID" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
