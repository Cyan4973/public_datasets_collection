#!/usr/bin/env bash
# Decode the two locally downloaded MagNet Cycle.mat files (MATLAB v7.3/HDF5,
# pure-stdlib parser) and emit one raw little-endian float64 sample per
# measurement column of /Data/Voltage and /Data/Current (1024 values each).
# Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="princeton_magnet_ferrite_single_cycle_vi_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"
export PYTHONDONTWRITEBYTECODE=1

check_sha() {
  [ "$(sha256sum "$DOWNLOAD_DIR/$1" | cut -d' ' -f1)" = "$2" ] \
    || { echo "FATAL: $1 missing or sha256 mismatch; run download.sh" >&2; exit 1; }
}
check_sha 3E6_TX-22-14-6.4_Data1_Cycle.mat 122c97902004149a6e33e4bffc9adb93dd07f2dc11c2a2bb12ffbdbb9d40032f
check_sha N30_22.1X13.7X6.35_Data1_Cycle.mat d2deca26443cc19055a3262d3b3b3a46ee38403acf6911ec29c129307aec0c5a

python3 -I "$RECIPE_DIR/scripts/selftest.py"
python3 -I "$RECIPE_DIR/scripts/magnet_cycle.py" build --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
