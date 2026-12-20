#!/usr/bin/env bash
# Independently re-derive every sample (regex tokenizer, no csv module) and
# check bytes, index fields, the missing-value/year-drop policy, degeneracy
# and manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usda_fgis_export_grain_lot_weight_lb_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
( cd "$DOWNLOAD_DIR" && sha256sum --check --strict --quiet "$RECIPE_DIR/checksums.sha256" )
echo "sha256_pin=verified"

python3 -I "$RECIPE_DIR/scripts/fgis.py" verify \
  --pins "$RECIPE_DIR/resources.tsv" \
  --downloads "$DOWNLOAD_DIR" \
  --data-root "$DATA_ROOT" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
