#!/usr/bin/env bash
# Independently re-derive every sample from the downloaded ASCII grids (separate decoder),
# apply the same missing-value policy (999 -> -128, codes -99..998, drop days with any code > 127 or fill
# >= 80%), and check samples byte-for-byte, index fields, manifest totals, year coverage
# and non-degeneracy.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_gsfc_toms_nimbus7_l3_reflectivity_pct_i8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/verify_toms.py" "$DATA_ROOT" "$RECIPE_DIR/manifest.toml" "$RECIPE_DIR/scripts/plan.tsv"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
