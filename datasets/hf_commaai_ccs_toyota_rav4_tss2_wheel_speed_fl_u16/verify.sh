#!/usr/bin/env bash
# Independent verification: re-derive the segment selection, re-hash every
# rlog, re-decode it with a separate Cap'n Proto walker (scripts/verify_ccs.py
# shares no code with the build), re-apply the drop rule, compare every
# sample byte, and reconcile index, build stats and manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ABS="$DATA_DIR" ;; *) DATA_ABS="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_commaai_ccs_toyota_rav4_tss2_wheel_speed_fl_u16"
LOG_DIR="$DATA_ABS/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/verify_ccs.py" \
  --downloads "$DATA_ABS/downloads/$DATASET_ID" \
  --samples-dir "$DATA_ABS/samples/$DATASET_ID" \
  --index "$DATA_ABS/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ABS/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$DATA_ABS" \
  --plan "$RECIPE_DIR/segments.tsv" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
