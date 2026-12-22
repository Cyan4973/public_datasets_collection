#!/usr/bin/env bash
# Verify: independently re-derive every sample from the local EDR products by
# byte slicing and compare byte-for-byte; re-apply the exclusion rules; check
# the index, manifest totals, floors and degeneracy.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pds_msl_dan_active_ctn_die_away_counts_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/verify_samples.py" \
  --recipe-dir "$RECIPE_DIR" --data-root "$DATA_ROOT" --dataset-id "$DATASET_ID"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
