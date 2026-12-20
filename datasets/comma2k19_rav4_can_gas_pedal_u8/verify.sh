#!/usr/bin/env bash
# Independent verification: re-derive the RAV4 segment set from the
# downloaded central directories, re-inflate every raw_can member, re-parse
# NPY headers with a separate parser, re-decode every GAS_PEDAL frame
# (separate Toyota checksum and Motorola bit extraction), re-apply the
# degenerate-series and GAS_RELEASED cross-check rules, compare sample bytes
# exactly, and reconcile the index, build stats and manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ABS="$DATA_DIR" ;; *) DATA_ABS="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="comma2k19_rav4_can_gas_pedal_u8"
LOG_DIR="$DATA_ABS/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/rav4_gas_pedal.py" verify \
  --downloads "$DATA_ABS/downloads/$DATASET_ID" \
  --samples-dir "$DATA_ABS/samples/$DATASET_ID" \
  --index "$DATA_ABS/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ABS/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$DATA_ABS" \
  --chunks "$RECIPE_DIR/chunks.tsv" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
