#!/usr/bin/env bash
# Independently re-derive every sample from the local MPEG-2 files (second,
# separately written decoder) and check the index and manifest.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ia_prelinger_mpeg2_forward_motion_vector_horizontal_i16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
NPROC="$(nproc 2>/dev/null || echo 4)"
JOBS="${VERIFY_JOBS:-$(( NPROC < 24 ? NPROC : 24 ))}"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID jobs=$JOBS"

python3 -I "$RECIPE_DIR/scripts/selftest.py"
python3 -I "$RECIPE_DIR/scripts/verify_samples.py" "$RECIPE_DIR" "$DATA_ROOT" "$JOBS"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
