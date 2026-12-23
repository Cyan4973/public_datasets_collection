#!/usr/bin/env bash
# Build one raw uint8 sample per CMMD DICOM mammogram from local downloads only.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
cd "$REPO_ROOT"
DATA_DIR="${DATA_DIR:-.data}"
ID="tcia_cmmd_native8bit_mammogram_pixels_u8"
LOG_DIR="$DATA_DIR/logs/$ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start $ID DATA_DIR=$DATA_DIR"

python3 -I "$RECIPE_DIR/scripts/cmmd_u8.py" build \
  --download-dir "$DATA_DIR/downloads/$ID" \
  --pins "$RECIPE_DIR/pinned_series.tsv" \
  --samples-dir "$DATA_DIR/samples/$ID/cmmd_mammogram_pixel_u8" \
  --index "$DATA_DIR/index/$ID/samples.jsonl" \
  --stats "$DATA_DIR/filtered/$ID/ingest_stats.json" \
  --data-root "$DATA_DIR"

echo "[$(date -Is)] build done $ID"
