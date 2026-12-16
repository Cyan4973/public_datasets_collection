#!/usr/bin/env bash
# Inflate each downloaded WLTP member (local files only), decode meas.Ah and
# meas.Current, and emit one raw little-endian float64 sample per test file per
# series plus the sample index and ingest summary.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="borealis_mcmaster_a123_hev_wltp_aging_ah_current_f64"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
python3 "$RECIPE_DIR/scripts/borealis_wltp.py" selftest
python3 "$RECIPE_DIR/scripts/borealis_wltp.py" check-cd \
  --selection "$RECIPE_DIR/selection.tsv" --downloads "$DATA_ROOT/downloads/$DATASET_ID"
python3 "$RECIPE_DIR/scripts/borealis_wltp.py" build \
  --selection "$RECIPE_DIR/selection.tsv" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --samples-dir "$DATA_ROOT/samples/$DATASET_ID" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
