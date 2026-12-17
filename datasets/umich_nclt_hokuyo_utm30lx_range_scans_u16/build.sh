#!/usr/bin/env bash
# Build per-session UTM-30LX range-code samples from the local gzip prefixes.
# Uses only files under $DATA_DIR/downloads/<id>/ written by download.sh.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="umich_nclt_hokuyo_utm30lx_range_scans_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
SAMPLES_DIR="$DATA_ROOT/samples/$DATASET_ID"
INDEX_DIR="$DATA_ROOT/index/$DATASET_ID"
FILTERED_DIR="$DATA_ROOT/filtered/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/nclt_hokuyo.py"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$TOOL" self-test

# Rebuild from scratch: only this recipe's two series directories are replaced.
for series in hokuyo_utm30lx_range_code_u16 hokuyo_scan_utime_u64; do
  if [ -d "$SAMPLES_DIR/$series" ]; then
    find "$SAMPLES_DIR/$series" -maxdepth 1 -type f -name '*.bin' -delete
  fi
done
mkdir -p "$SAMPLES_DIR" "$INDEX_DIR" "$FILTERED_DIR"

python3 -I "$TOOL" build \
  --sessions "$RECIPE_DIR/sessions.tsv" \
  --downloads "$DOWNLOAD_DIR" \
  --samples "$SAMPLES_DIR" \
  --index "$INDEX_DIR/samples.jsonl" \
  --stats "$FILTERED_DIR/build_stats.json" \
  --dataset-id "$DATASET_ID"

echo "[$(date -Is)] build done index=$INDEX_DIR/samples.jsonl"
