#!/usr/bin/env bash
# Local-only build: decode every downloaded TOYOTA_RAV4_TSS2 rlog, keep the
# bus-0 (src 0) WHEEL_SPEEDS (0xAA) frames, and emit the raw 15-bit
# WHEEL_SPEED_FL code of each frame as one little-endian uint16 sample per
# one-minute segment, plus the sample index and ingest stats.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ABS="$DATA_DIR" ;; *) DATA_ABS="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_commaai_ccs_toyota_rav4_tss2_wheel_speed_fl_u16"
LOG_DIR="$DATA_ABS/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/ccs_wheel.py"
DOWNLOAD_DIR="$DATA_ABS/downloads/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$PY" selftest
python3 -I "$PY" check-small --table "$RECIPE_DIR/small_files.tsv" --dir "$DOWNLOAD_DIR/small"
python3 -I "$PY" check-plan --database "$DOWNLOAD_DIR/small/database.json" --plan "$RECIPE_DIR/segments.tsv"
python3 -I "$PY" build \
  --plan "$RECIPE_DIR/segments.tsv" \
  --downloads "$DOWNLOAD_DIR" \
  --samples-dir "$DATA_ABS/samples/$DATASET_ID" \
  --index "$DATA_ABS/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ABS/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$DATA_ABS"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
