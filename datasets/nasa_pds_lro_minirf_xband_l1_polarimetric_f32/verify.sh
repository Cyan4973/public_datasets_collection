#!/usr/bin/env bash
# Verify: independently re-derive every band sample from the local strips
# (separate label parser and struct-based decode), compare byte-for-byte,
# re-apply the exclusion rules, and check index fields, manifest totals and
# degeneracy.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pds_lro_minirf_xband_l1_polarimetric_f32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/verify_samples.py" \
  --recipe-dir "$RECIPE_DIR" --data-root "$DATA_ROOT" --dataset-id "$DATASET_ID"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
