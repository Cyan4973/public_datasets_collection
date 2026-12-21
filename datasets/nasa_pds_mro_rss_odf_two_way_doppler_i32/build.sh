#!/usr/bin/env bash
# Build little-endian int32 samples of the MRO ODF two-way X-band Doppler
# observable (Item 4 integer part, Item 5 fractional part) from the local
# pinned ODFs (no network). One sample per (ODF, receiving station, Doppler
# channel) track, in stored time order. See scripts/odf.py.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pds_mro_rss_odf_two_way_doppler_i32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/odf.py" build "$RECIPE_DIR" "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
