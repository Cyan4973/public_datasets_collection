#!/usr/bin/env bash
# Decode the downloaded OPeNDAP projections (local files only) and emit one raw
# little-endian float32 sample per survey line-data file and per variable
# (uranium -> eU ppm, potassium -> K %), fill values removed.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nci_ga_wa_radiometric_line_eu_k_f32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/dods.py"
python3 -I "$RECIPE_DIR/scripts/wa_rad.py" --recipe "$RECIPE_DIR" build --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
