#!/usr/bin/env bash
# Local-only build: walk every pinned breakline shapefile (.shp record
# headers, big-endian lengths, little-endian content) and emit the per-vertex
# Z arrays of all PolygonZ/PolyLineZ records, concatenated in stored record
# order, as little-endian float64; one sample per shapefile.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="usgs_3dep_hydroflattening_breakline_vertex_z_f64"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
REGIME="$(cat "$RECIPE_DIR/regime.txt")"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID regime=$REGIME"

python3 -I "$RECIPE_DIR/scripts/breakline_z.py" selftest
python3 -I "$RECIPE_DIR/scripts/breakline_z.py" build \
  --repo-root "$REPO_ROOT" --data-dir "$DATA_DIR" --sources "$RECIPE_DIR/sources.tsv" --regime "$REGIME"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
