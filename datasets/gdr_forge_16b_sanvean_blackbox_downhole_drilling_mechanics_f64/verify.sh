#!/usr/bin/env bash
# Independently re-derive every sample with a second parser (own ZIP
# central-directory walk, raw inflate with CRC check, plain line splitting),
# compare bytes and index rows, apply the same missing-value and exclusion
# policy, reject constant/duplicate samples, and check manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="gdr_forge_16b_sanvean_blackbox_downhole_drilling_mechanics_f64"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
ZIP_PATH="$DATA_ROOT/downloads/$DATASET_ID/Sanvean_Data_with_Black_Box_OUTPUT_DATA.zip"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/forge_bbhf.py" verify --zip "$ZIP_PATH" --data-root "$DATA_ROOT" \
  --manifest "$RECIPE_DIR/manifest.toml"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
