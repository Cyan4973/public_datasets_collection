#!/usr/bin/env bash
# Decode the downloaded ARCO-ERA5 ptype Zarr chunks (local files only) into one uint8
# code field [721 x 1440] per hourly chunk, plus the sample index.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="google_arco_era5_hourly_precipitation_type_code_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/blosc1.py"
python3 -I "$RECIPE_DIR/scripts/build_ptype.py" "$DATA_ROOT" "$DATASET_ID" "$RECIPE_DIR/chunk_plan.tsv"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
