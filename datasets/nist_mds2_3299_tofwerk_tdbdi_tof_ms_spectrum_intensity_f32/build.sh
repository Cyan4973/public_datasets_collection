#!/usr/bin/env bash
# Build raw little-endian float32 TofData spectrum samples from the locally
# downloaded mds2-3299 TofDaq members (no network access).
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nist_mds2_3299_tofwerk_tdbdi_tof_ms_spectrum_intensity_f32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I -B "$RECIPE_DIR/scripts/selftest.py"
python3 -I -B "$RECIPE_DIR/scripts/build_samples.py" "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
