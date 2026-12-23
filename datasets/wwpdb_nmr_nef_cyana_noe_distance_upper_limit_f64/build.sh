#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/scripts/common.sh"
mkdir -p "$LOG_DIR" "$DATA_ROOT/filtered/$DATASET_ID" "$DATA_ROOT/index/$DATASET_ID" "$DATA_ROOT/samples/$DATASET_ID"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
[ -s "$DOWNLOAD_DIR/download_status.tsv" ] || { echo "run download.sh first" >&2; exit 1; }
python3 -I "$RECIPE_DIR/scripts/nef_build.py" \
  --file-list "$RECIPE_DIR/file_list.tsv" \
  --status "$DOWNLOAD_DIR/download_status.tsv" \
  --nef-dir "$DOWNLOAD_DIR/nef" \
  --samples-dir "$DATA_ROOT/samples/$DATASET_ID" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --excluded "$DATA_ROOT/filtered/$DATASET_ID/excluded_entries.jsonl" \
  --data-root "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
