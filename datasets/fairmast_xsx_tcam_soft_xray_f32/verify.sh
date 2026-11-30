#!/usr/bin/env bash
# Independently re-derive every sample (pure-Python LZ4 path, separate placement
# code) and check bytes, index rows, manifest totals, the no-NaN / live-chord
# policy and the per-chord ADC lattice.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fairmast_xsx_tcam_soft_xray_f32"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/blosc_lz4.py" selftest
python3 -I "$RECIPE_DIR/scripts/verify_fairmast_tcam.py" \
  --data-dir "$DATA_DIR" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
