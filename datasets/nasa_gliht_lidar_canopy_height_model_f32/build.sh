#!/usr/bin/env bash
# Build: local files only. Runs the decoder self-test, re-checks every pinned
# archive against download_plan.tsv (size + SHA-256), decodes every
# <campaign>_l<L>s<S>_CHM.tif strip of the 30 campaigns, applies the pinned
# strip quality rule (drop all-NaN strips, strips where one value - NaN or 0 -
# fills >= 80% of pixels, and strips with < 10,000 finite non-zero heights),
# keeps at most 4 evenly spaced qualifying strips per campaign, and writes one
# raw row-major little-endian float32 raster per kept strip plus the sample
# index (scripts/gliht_chm.py build). NaN (outside the swath) and exact zeros
# are kept in place.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_gliht_lidar_canopy_height_model_f32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/gliht_chm.py" selftest
python3 -I "$RECIPE_DIR/scripts/gliht_chm.py" build --data-dir "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
