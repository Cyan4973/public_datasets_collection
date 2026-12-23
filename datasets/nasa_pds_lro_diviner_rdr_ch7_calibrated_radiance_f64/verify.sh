#!/usr/bin/env bash
# Verify: independently re-derive every sample from the local zips (raw
# local-header parse + zlib inflate + fixed DLRE_RDR.FMT byte slices) and
# compare byte-for-byte; check index fields, manifest totals and degeneracy.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pds_lro_diviner_rdr_ch7_calibrated_radiance_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/verify_samples.py" --self-test
python3 -I "$RECIPE_DIR/scripts/verify_samples.py" \
  --recipe-dir "$RECIPE_DIR" --data-root "$DATA_ROOT" --dataset-id "$DATASET_ID"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
