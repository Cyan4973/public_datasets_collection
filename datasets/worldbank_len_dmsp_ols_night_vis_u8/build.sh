#!/usr/bin/env bash
# Build: local files only. Runs the decoder self-test, then decodes IFD 0 of
# each of the 12 pinned local vis COGs (MD5 and SHA-256 re-checked), clips edge
# tiles to the image width x height (IFD 0 edge padding is 0, not 255), drops
# the 255 no-data pixels, and writes the remaining DN (0..63) of each segment in
# row-major order as one raw uint8 sample, plus the sample index
# (scripts/dmsp_cog.py build). Segments are decoded in parallel
# (DMSP_WORKERS, default 12).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="worldbank_len_dmsp_ols_night_vis_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/dmsp_cog.py" selftest
python3 -I "$RECIPE_DIR/scripts/dmsp_cog.py" build --data-dir "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
