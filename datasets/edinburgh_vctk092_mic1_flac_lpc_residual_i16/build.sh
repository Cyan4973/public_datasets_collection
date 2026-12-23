#!/usr/bin/env bash
# Build one raw little-endian int16 FLAC-residual sample per pinned VCTK mic1
# utterance FLAC, from local files only (downloads/<id>/flac/ written by
# download.sh). Runs the synthetic-encoder self-test first.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="edinburgh_vctk092_mic1_flac_lpc_residual_i16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
JOBS="${BUILD_JOBS:-8}"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID jobs=$JOBS"

python3 -I "$RECIPE_DIR/scripts/selftest.py"
python3 -I "$RECIPE_DIR/scripts/build_samples.py" "$RECIPE_DIR" "$DATA_ROOT" "$JOBS"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
