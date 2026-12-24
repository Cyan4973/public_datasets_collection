#!/usr/bin/env bash
# Decode the five pinned OptaSense HDF5 files (local files only) into one raw
# little-endian int32 sample per selected locus trace (loci 942, 974, ...,
# 32430 of Acquisition/Raw[0]/RawData), plus the sample index and ingest
# statistics.  Runs the synthetic HDF5 self-test first.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ooi_rca_optasense_quantx_das_unwrapped_phase_i32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1
python3 "$RECIPE_DIR/scripts/selftest.py"
python3 "$RECIPE_DIR/scripts/build.py" --repo-root "$REPO_ROOT" --data-dir "$DATA_DIR"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
