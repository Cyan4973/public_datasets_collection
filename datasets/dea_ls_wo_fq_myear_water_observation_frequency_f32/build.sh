#!/usr/bin/env bash
# Build: decoder self-test, then decode IFD0 of each pinned frequency COG into
# one raw little-endian float32 3200x3200 grid per tile (local files only).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="dea_ls_wo_fq_myear_water_observation_frequency_f32"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
python3 -I -B "$RECIPE_DIR/scripts/selftest_decoder.py"
python3 -I -B "$RECIPE_DIR/scripts/build_samples.py" "$RECIPE_DIR/sources.tsv" "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
