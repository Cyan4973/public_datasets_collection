#!/usr/bin/env bash
# Local-only build: stream each pinned zip-wrapped LAS 1.2 PDRF 3 tile and emit
# its native uint16 Intensity field (record offset 12) as one raw
# little-endian sample per tile, in stored point order. Tiles are processed in
# parallel (JOBS, default auto).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ROOT="$DATA_DIR" ;; *) ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="virtual_shizuoka_fy2019_mms_las_intensity_u16"
LOG_DIR="$ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/vsz_intensity.py" build \
  --sources "$RECIPE_DIR/sources.tsv" \
  --data-root "$ROOT" \
  --jobs "${JOBS:-0}"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
