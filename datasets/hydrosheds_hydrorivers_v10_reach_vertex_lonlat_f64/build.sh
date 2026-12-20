#!/usr/bin/env bash
# Build: local files only. Runs the parser self-test, then decodes each of the
# nine local HydroRIVERS v1.0 regional .shp members (read from the pinned zips
# with Python zipfile, CRC-checked) and writes, per region, one raw
# little-endian float64 stream of vertex X (longitude) and one of vertex Y
# (latitude), de-interleaved from the PolyLine point arrays in stored record
# order, plus the sample index and ingest statistics (scripts/hydrorivers.py).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hydrosheds_hydrorivers_v10_reach_vertex_lonlat_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/hydrorivers.py" selftest
python3 -I "$RECIPE_DIR/scripts/hydrorivers.py" build --data-dir "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
