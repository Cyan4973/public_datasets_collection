#!/usr/bin/env bash
# Build one little-endian int16 centi-degC external-temperature sample per LAT2800S deployment x winter
# from the four local Movebank winter-half zips + reference data (no network). The ~1.2-2.4 GB CSV
# members are streamed, never extracted.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="movebank_coats_murre_lotek_lat2800_external_temp_centi_i16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/murre_temp.py" selftest
python3 -I "$RECIPE_DIR/scripts/murre_temp.py" check-meta --data-root "$DATA_ROOT"
python3 -I "$RECIPE_DIR/scripts/murre_temp.py" build --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
