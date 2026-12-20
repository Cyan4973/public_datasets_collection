#!/usr/bin/env bash
# Local-only: decode the downloaded state RDB files into one little-endian
# float32 peak_va sample per state, plus the sample index.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usgs_nwis_annual_peak_streamflow_cfs_f32"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/peakflow.py" selftest
python3 -I "$RECIPE_DIR/scripts/peakflow.py" build \
  --states "$RECIPE_DIR/states.tsv" --data-dir "$DATA_DIR"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
