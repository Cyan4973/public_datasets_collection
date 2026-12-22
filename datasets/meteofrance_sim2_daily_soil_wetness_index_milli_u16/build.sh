#!/usr/bin/env bash
# Decode the SWI column of each pinned QUOT_SIM2_<year>.csv.gz (local files
# only) into one little-endian uint16 milli-SWI sample per year.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="meteofrance_sim2_daily_soil_wetness_index_milli_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/sim2_swi.py" build \
  --sources "$RECIPE_DIR/sources.tsv" --data-root "$DATA_ROOT" --workers "${BUILD_WORKERS:-8}"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
