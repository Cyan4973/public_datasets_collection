#!/usr/bin/env bash
# Independently re-derive every sample by fully decoding each local FLAC
# (Rice residuals + LPC/FIXED prediction, PCM MD5 == STREAMINFO MD5) and
# check samples, index and manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ia_hamilton_soundscape_flac_lpc_qlp_coeffs_i16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
JOBS="${VERIFY_JOBS:-12}"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID jobs=$JOBS"

python3 -I "$RECIPE_DIR/scripts/selftest.py"
python3 -I "$RECIPE_DIR/scripts/verify_samples.py" "$RECIPE_DIR" "$DATA_ROOT" "$JOBS"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
