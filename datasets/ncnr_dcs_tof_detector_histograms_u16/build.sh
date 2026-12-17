#!/usr/bin/env bash
# Build: run the synthetic Octave-1-L parser self-test, then decode the pinned
# local DCS run files in sources.tsv order, apply the pinned selection rule
# (1024x913 float64 histodata, no calibration/empty/dark/white-beam comment,
# integral counts within 0..65535, zero fraction <= 0.65, >= 16 distinct
# values, at most 2 runs per cycle from distinct 'user' strings, no duplicate
# payloads) and emit each kept run's histodata as one little-endian uint16
# sample in stored column-major (detector-major) order.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="ncnr_dcs_tof_detector_histograms_u16"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/selftest_octave.py"
python3 -I "$RECIPE_DIR/scripts/dcs_recipe.py" build \
  --sources "$RECIPE_DIR/sources.tsv" --repo-root "$REPO_ROOT" --data-dir "$DATA_DIR"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
