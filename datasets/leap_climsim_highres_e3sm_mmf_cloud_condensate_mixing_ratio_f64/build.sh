#!/usr/bin/env bash
# Decode the locally downloaded big-endian state_q0002/state_q0003 slabs into
# one raw little-endian float64 (lev=60 x ncol=21600) sample per variable per
# selected timestep (bit-exact byte swap) and write the sample index. Uses only files under ${DATA_DIR:-.data}.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="leap_climsim_highres_e3sm_mmf_cloud_condensate_mixing_ratio_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

if [ ! -f "$DOWNLOAD_DIR/DOWNLOAD_OK" ]; then
  echo "FATAL: $DOWNLOAD_DIR/DOWNLOAD_OK missing; run download.sh first" >&2
  exit 1
fi
python3 "$RECIPE_DIR/scripts/selftest_cdf5.py"
python3 "$RECIPE_DIR/scripts/climsim_hr.py" selftest
python3 "$RECIPE_DIR/scripts/climsim_hr.py" build \
  --selection "$RECIPE_DIR/selection.tsv" \
  --download-dir "$DOWNLOAD_DIR" \
  --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
