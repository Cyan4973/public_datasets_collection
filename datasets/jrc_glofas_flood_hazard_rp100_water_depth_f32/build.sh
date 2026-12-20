#!/usr/bin/env bash
# Build: local files only. Runs the decoder self-test, re-checks every pinned
# tile against download_receipts.tsv (size + SHA-256), decodes each
# *_RP100_depth.tif (classic LE GeoTIFF, float32, Deflate, 256x256 blocks,
# sparse blocks = nodata, edge blocks clipped to 11999) together with its
# Permanent_WaterBodies uint8 mask (receipts re-checked too), drops nodata
# (-9999) and permanent-water (mask == 1, constant 1.000 m patch) pixels and
# writes the remaining depths in raster row-major order as raw
# little-endian float32, one sample per tile, plus the sample index and
# filtered/<id>/build_stats.json (scripts/glofas_depth.py build, decoder A).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="jrc_glofas_flood_hazard_rp100_water_depth_f32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/glofas_depth.py" selftest
python3 -I "$RECIPE_DIR/scripts/glofas_depth.py" build --data-dir "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
