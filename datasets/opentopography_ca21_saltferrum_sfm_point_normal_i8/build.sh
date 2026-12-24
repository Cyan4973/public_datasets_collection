#!/usr/bin/env bash
# Local-only build: decode the leading min(10, n_chunks) LASzip chunks of each
# pinned CA21_Salt / CA21_Ferrum LAZ tile prefix with tools/laz/laszip.py and
# emit two raw int8 arrays per tile, copied unchanged from the Metashape
# 'normals' extra bytes: normal z (record byte 28) and normal x (byte 26), in
# stored point order. Normal y (byte 27) is not emitted.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="opentopography_ca21_saltferrum_sfm_point_normal_i8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/build_normals.py" \
  --sources "$RECIPE_DIR/sources.tsv" \
  --data-root "$DATA_ROOT" \
  --laz-dir "$REPO_ROOT/tools/laz" \
  --jobs "${JOBS:-0}"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
