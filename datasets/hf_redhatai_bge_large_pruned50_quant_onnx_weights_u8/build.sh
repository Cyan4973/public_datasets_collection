#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_redhatai_bge_large_pruned50_quant_onnx_weights_u8"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
FILTER_DIR="$DATA_ROOT/filtered/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$FILTER_DIR" "$LOG_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
[[ -f "$DOWNLOAD_DIR/model.onnx" ]] || { echo "missing $DOWNLOAD_DIR/model.onnx; run download.sh first" >&2; exit 1; }
python3 -I "$RECIPE_DIR/scripts/bge_sparse_u8.py" selftest --out "$FILTER_DIR/selftest_synthetic.onnx"
python3 -I "$RECIPE_DIR/scripts/bge_sparse_u8.py" build \
  --onnx "$DOWNLOAD_DIR/model.onnx" \
  --data-root "$DATA_ROOT" \
  --stats "$FILTER_DIR/ingest_stats.json"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
