#!/usr/bin/env bash
# Independently re-derive every ESPRESSO S1D FLUX / ERR sample from the local downloads
# (array-based byteswap decoder, separate from the struct decoder used by build) and check
# bytes, index metadata, hashes, min/max of stored values, degeneracy and manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="eso_espresso_singlehr_s1d_stellar_flux_f64"
PRODUCTS_TSV="${PRODUCTS_TSV:-$RECIPE_DIR/products.tsv}"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/espresso_s1d.py" selftest
manifest_args=()
if [ "$PRODUCTS_TSV" = "$RECIPE_DIR/products.tsv" ]; then
  # Full run: realized sample counts and byte totals must match manifest.toml.
  manifest_args=(--manifest "$RECIPE_DIR/manifest.toml")
fi
python3 -I "$RECIPE_DIR/scripts/espresso_s1d.py" verify \
  --data-root "$DATA_ROOT" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --products "$PRODUCTS_TSV" "${manifest_args[@]}"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
