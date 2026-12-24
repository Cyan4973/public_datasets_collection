#!/usr/bin/env bash
# Decode the downloaded Nimbus-7 TOMS V8 Level-3 daily reflectivity grids (local files only)
# into one int8 [180][288] sample per day (999 fill -> -128), drop days holding any code > 127 or whose fill fraction
# is >= 80%, and write the sample index plus per-day statistics.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_gsfc_toms_nimbus7_l3_reflectivity_pct_i8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/toms_refl.py" selftest
python3 -I "$RECIPE_DIR/scripts/toms_refl.py" build "$DATA_ROOT" "$DATASET_ID" "$RECIPE_DIR/scripts/plan.tsv"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
