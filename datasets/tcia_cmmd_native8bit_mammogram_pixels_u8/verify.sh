#!/usr/bin/env bash
# Independently re-derive every CMMD uint8 sample from the downloaded DICOM files.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
cd "$REPO_ROOT"
DATA_DIR="${DATA_DIR:-.data}"
ID="tcia_cmmd_native8bit_mammogram_pixels_u8"
LOG_DIR="$DATA_DIR/logs/$ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start $ID DATA_DIR=$DATA_DIR"

python3 -I "$RECIPE_DIR/scripts/verify_cmmd_u8.py" \
  --download-dir "$DATA_DIR/downloads/$ID" \
  --pins "$RECIPE_DIR/pinned_series.tsv" \
  --samples-dir "$DATA_DIR/samples/$ID/cmmd_mammogram_pixel_u8" \
  --index "$DATA_DIR/index/$ID/samples.jsonl" \
  --manifest "$RECIPE_DIR/manifest.toml" \
  --data-root "$DATA_DIR"

echo "[$(date -Is)] verify done $ID"
