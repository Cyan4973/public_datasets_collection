#!/usr/bin/env bash
# Decode the 10 selected EDX spectrum-image cubes from the local pinned zip
# (local files only) into one raw uint8 [162, 128, 4000] sample per tilt, plus
# the sample index and filtered/<id>/build_stats.json.  Runs the synthetic
# reader self-test first.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nist_mds2_3631_srm2135c_stem_edx_spectrum_image_counts_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"
export PYTHONDONTWRITEBYTECODE=1
python3 -I "$RECIPE_DIR/scripts/selftest.py"
python3 -I "$RECIPE_DIR/scripts/build.py" --data-dir "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
