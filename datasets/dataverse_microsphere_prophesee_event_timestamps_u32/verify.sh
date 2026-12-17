#!/usr/bin/env bash
# Independently re-inflate every member and re-parse it row by row (separate
# code path from build), compare each emitted sample word-for-word, check the
# stored words alone (non-decreasing, non-constant, enough distinct values,
# no duplicate samples), re-derive index rows and summary, and check the
# manifest sample_count/total_size_bytes against the realized output.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dataverse_microsphere_prophesee_event_timestamps_u32"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TOOL="$RECIPE_DIR/scripts/microsphere_events.py"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"
python3 -I "$TOOL" check-cd --selection "$RECIPE_DIR/selection.tsv" --downloads "$DATA_ROOT/downloads/$DATASET_ID"
python3 -I "$TOOL" verify \
  --selection "$RECIPE_DIR/selection.tsv" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --samples-dir "$DATA_ROOT/samples/$DATASET_ID" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$DATA_ROOT" \
  --manifest "$RECIPE_DIR/manifest.toml"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
