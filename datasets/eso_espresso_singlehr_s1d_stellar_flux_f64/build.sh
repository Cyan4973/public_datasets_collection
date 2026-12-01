#!/usr/bin/env bash
# Build ESPRESSO S1D FLUX / ERR little-endian float64 samples from the locally fetched
# header + FLUX/ERR byte spans (no network access).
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
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/espresso_s1d.py" selftest
python3 -I "$RECIPE_DIR/scripts/espresso_s1d.py" build \
  --data-root "$DATA_ROOT" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --products "$PRODUCTS_TSV"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
