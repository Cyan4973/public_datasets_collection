#!/usr/bin/env bash
# Build the Fz ADC-code series from local files only (no network).
set -euo pipefail

DATASET_ID="mendeley_horst_gait_kistler_forceplate_fz_adc_i16"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"
python3 -I -B "$RECIPE_DIR/scripts/horst.py" build \
  --data-root "$DATA_ROOT" \
  --download-dir "$DATA_ROOT/downloads/$DATASET_ID" \
  --extracted-dir "$DATA_ROOT/extracted/$DATASET_ID" \
  --samples-dir "$DATA_ROOT/samples/$DATASET_ID" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
