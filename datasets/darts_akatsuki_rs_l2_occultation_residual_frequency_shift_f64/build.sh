#!/usr/bin/env bash
# Local files only: read the five validated volume zips written by download.sh
# and emit one raw little-endian float64 sample per UDSC64 occultation pass
# (52 passes) holding column 12 'RESIDUAL CALIBRATED X-BAND FREQUENCY SHIFT'
# in row order, plus filtered/<id>/selection.tsv and index/<id>/samples.jsonl.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="darts_akatsuki_rs_l2_occultation_residual_frequency_shift_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

# Synthetic self-test of the label/table/zip readers and of the verifier first.
(cd "$(mktemp -d)" && python3 -I -B "$RECIPE_DIR/scripts/selftest.py")

[[ -s "$DATA_ROOT/downloads/$DATASET_ID/SHA256SUMS" ]] || {
  echo "missing SHA256SUMS: run download.sh first" >&2; exit 1; }

python3 -I -B "$RECIPE_DIR/scripts/akatsuki_rs.py" build --repo-root "$REPO_ROOT" \
  --data-dir "$DATA_DIR" --products "$RECIPE_DIR/products.tsv" --expect-samples 52

echo "[$(date -Is)] build done dataset=$DATASET_ID"
