#!/usr/bin/env bash
# Independently re-inflate each pinned member (raw zlib from its local header),
# byte-compare samples, recheck index fields/statistics and logic-tree coverage.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="opensha_ucerf3_fm31_branch_rupture_rates_f64"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/ucerf3_rates.py" verify \
  --archive "$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID/full_ucerf3_compound_sol.zip" \
  --pins "$RECIPE_DIR/scripts/selected_members.tsv" \
  --data-root "$REPO_ROOT/$DATA_DIR" \
  --samples-dir "$REPO_ROOT/$DATA_DIR/samples/$DATASET_ID" \
  --index "$REPO_ROOT/$DATA_DIR/index/$DATASET_ID/samples.jsonl" \
  --expected-count 72 \
  --expected-bytes 146134656

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
