#!/usr/bin/env bash
# Build: local files only. See README.md and scripts/bluetopo.py (build).
# Runs the decoder self-test, then decodes IFD 0 of each of the 44 pinned local
# BlueTopo GeoTIFFs (size and download_plan.tsv SHA-256 checked), keeps sample 0
# (Elevation) of the pixel-interleaved float32 triples, crops the 512 x 512 tile
# padding to ImageWidth x ImageLength and writes one raw row-major little-endian
# float32 raster per tile (NaN no-data kept in place, bit pattern unchanged),
# plus the sample index and per-tile statistics. Tiles are decoded in parallel
# (BLUETOPO_WORKERS, default 8).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_ocs_bluetopo_4m_bathymetry_elevation_f32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/bluetopo.py" selftest
python3 -I "$RECIPE_DIR/scripts/bluetopo.py" build --data-dir "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
