#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ibm_plex_adobe_source_otf_gpos_pair_kerning_xadvance_i16"
SERIES_ID="plex_gpos_pair_kerning_xadvance_i16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

# 1) build-side parser self-test on a hand-built synthetic GPOS table
python3 -I "$RECIPE_DIR/scripts/gpos_kern.py" selftest
# 2) independent re-decode and byte-for-byte comparison
python3 -I "$RECIPE_DIR/scripts/verify_kern.py" \
  --recipe-dir "$RECIPE_DIR" \
  --data-root "$DATA_ROOT" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --samples-dir "$DATA_ROOT/samples/$DATASET_ID" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --dataset-id "$DATASET_ID" \
  --series-id "$SERIES_ID"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
