#!/usr/bin/env bash
# Independently re-derive every sample from the downloaded FITS files (separate
# decoder in scripts/verify_samples.py) and check bytes, codes, label table,
# skip policy, index fields, degeneracy and the manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_goesr_suvi_l2_thematic_map_feature_class_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"
export PYTHONDONTWRITEBYTECODE=1

python3 -I "$RECIPE_DIR/scripts/verify_samples.py" \
  --recipe-dir "$RECIPE_DIR" \
  --data-root "$DATA_ROOT" \
  --dataset-id "$DATASET_ID"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
