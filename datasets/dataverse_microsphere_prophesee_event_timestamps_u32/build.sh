#!/usr/bin/env bash
# Local files only: re-check the dataset record and central directories, inflate
# each downloaded N.csv member, validate every row, and emit the t column as one
# raw little-endian uint32 sample per recording plus the sample index.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dataverse_microsphere_prophesee_event_timestamps_u32"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TOOL="$RECIPE_DIR/scripts/microsphere_events.py"
SELECTION="$RECIPE_DIR/selection.tsv"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
python3 -I "$TOOL" selftest
python3 -I "$TOOL" check-meta --selection "$SELECTION" --dataset-json "$DOWNLOAD_DIR/dataset_v2.0.json"
python3 -I "$TOOL" check-cd --selection "$SELECTION" --downloads "$DOWNLOAD_DIR"
python3 -I "$TOOL" build \
  --selection "$SELECTION" \
  --downloads "$DOWNLOAD_DIR" \
  --samples-dir "$DATA_ROOT/samples/$DATASET_ID" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
