#!/usr/bin/env bash
# Build one raw uint8 sample (378 range bins x 512 beams) per pinned CANOE
# Oculus M3000d sonar frame from the local PNGs (no network access).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="canoe_oculus_m3000d_imaging_sonar_polar_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

if [ ! -s "$DOWNLOAD_DIR/DATA_LICENSE.md" ]; then
  echo "FATAL: missing $DOWNLOAD_DIR/DATA_LICENSE.md; run download.sh first" >&2
  exit 1
fi

python3 -I "$RECIPE_DIR/scripts/selftest.py"
python3 -I "$RECIPE_DIR/scripts/canoe_build.py" build "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
