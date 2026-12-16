#!/usr/bin/env bash
# Build: local files only. Runs the decoder self-test, then decodes the six
# pinned local DIR GeoTIFFs and writes one raw uint8 sample per continental
# region (valid cells in row-major order, edge-tile padding cropped, nodata 255
# dropped, every kept value checked against the D8 alphabet
# {0,1,2,4,8,16,32,64,128}), the sample index, and ingest statistics
# (scripts/hydrodir.py). Parallelism: HYDRODIR_WORKERS (default min(24, nproc)).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hydrosheds_v1_flow_direction_30s_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/hydrodir.py" selftest
python3 -I "$RECIPE_DIR/scripts/hydrodir.py" build --data-dir "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
