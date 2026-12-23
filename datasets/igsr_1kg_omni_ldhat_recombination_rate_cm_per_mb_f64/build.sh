#!/usr/bin/env bash
# Build one little-endian float64 sample per population x autosome map file
# (Rate(cM/Mb) column, file order; Filtered=1 rows and the terminal row
# dropped) from the local OMNI LDhat tars.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="igsr_1kg_omni_ldhat_recombination_rate_cm_per_mb_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/omni_map.py" self-test
python3 -I "$RECIPE_DIR/scripts/omni_map.py" build "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
