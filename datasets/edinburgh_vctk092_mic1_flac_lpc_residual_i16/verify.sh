#!/usr/bin/env bash
# Independently re-derive every sample with a second FLAC decoder (bit-string
# based, no shared code), check PCM MD5 == STREAMINFO MD5, byte equality of
# each sample, the int16 drop policy, non-degeneracy, index and manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="edinburgh_vctk092_mic1_flac_lpc_residual_i16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
JOBS="${VERIFY_JOBS:-8}"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID jobs=$JOBS"

python3 -I "$RECIPE_DIR/scripts/selftest.py"
python3 -I "$RECIPE_DIR/scripts/verify_samples.py" "$RECIPE_DIR" "$DATA_ROOT" "$JOBS"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
