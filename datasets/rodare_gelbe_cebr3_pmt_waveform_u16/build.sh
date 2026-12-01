#!/usr/bin/env bash
# Build one uint16 sample (value & 0x3FFF, 1600 RF frames) per pinned run
# from the local tar.gz prefixes. Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ABS="$DATA_DIR" ;; *) DATA_ABS="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="rodare_gelbe_cebr3_pmt_waveform_u16"
LOG_DIR="$DATA_ABS/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

DL="$DATA_ABS/downloads/$DATASET_ID"
PY=(python3 -I "$RECIPE_DIR/scripts/rodare_cebr3.py")
"${PY[@]}" check-record --record "$DL/record_2807.json" --runs "$RECIPE_DIR/runs.tsv"
"${PY[@]}" check-select --xlsx "$DL/Data_table.xlsx" --runs "$RECIPE_DIR/runs.tsv"
"${PY[@]}" build \
  --runs "$RECIPE_DIR/runs.tsv" \
  --downloads "$DL" \
  --samples-dir "$DATA_ABS/samples/$DATASET_ID" \
  --index "$DATA_ABS/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ABS/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$DATA_ABS"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
