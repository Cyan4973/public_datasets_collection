#!/usr/bin/env bash
# Independently re-derive every GRAVITY_SC VIS2DATA / T3PHI sample from the local
# OIFITS extensions and check bytes, index metadata, hashes, ranges and manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="eso_vlti_gravity_hires_oifits_vis2_closure_phase_f64"
PRODUCTS_TSV="${PRODUCTS_TSV:-$RECIPE_DIR/products.tsv}"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/gravity_oifits.py" selftest
manifest_args=()
if [ "$PRODUCTS_TSV" = "$RECIPE_DIR/products.tsv" ]; then
  # Full run: realized sample counts and byte totals must match manifest.toml.
  manifest_args=(--manifest "$RECIPE_DIR/manifest.toml")
fi
python3 -I "$RECIPE_DIR/scripts/gravity_oifits.py" verify \
  --data-root "$DATA_ROOT" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --products "$PRODUCTS_TSV" "${manifest_args[@]}"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
