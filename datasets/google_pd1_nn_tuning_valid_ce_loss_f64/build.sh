#!/usr/bin/env bash
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_ROOT"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="google_pd1_nn_tuning_valid_ce_loss_f64"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/pd1_build.py" \
  --downloads "$DATA_DIR/downloads/$DATASET_ID" \
  --samples-dir "$DATA_DIR/samples/$DATASET_ID" \
  --index "$DATA_DIR/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_DIR/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$DATA_DIR"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
