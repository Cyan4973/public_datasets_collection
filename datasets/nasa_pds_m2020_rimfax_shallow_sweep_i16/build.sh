#!/usr/bin/env bash
# Decode the RIMFAX science table of every pinned EDR product (local files
# only) into one raw little-endian int16 sample per product.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
CANDIDATE_ID="nasa_pds_m2020_rimfax_shallow_sweep_i16"
SERIES_ID="rimfax_config26_traverse_sweep_i16"
LOG_DIR="$DATA_DIR/logs/$CANDIDATE_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start candidate=$CANDIDATE_ID"

python3 "$RECIPE_DIR/scripts/rimfax.py" build \
  --sources "$RECIPE_DIR/sources.tsv" \
  --download-dir "$DATA_DIR/downloads/$CANDIDATE_ID" \
  --samples-dir "$DATA_DIR/samples/$CANDIDATE_ID/$SERIES_ID" \
  --index "$DATA_DIR/index/$CANDIDATE_ID/samples.jsonl" \
  --stats "$DATA_DIR/filtered/$CANDIDATE_ID/build_summary.json" \
  --data-root "$DATA_DIR"

echo "[$(date -Is)] build done candidate=$CANDIDATE_ID"
