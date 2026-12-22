#!/usr/bin/env bash
# Decode cloud_in from the pinned Sentinel-3A SLSTR SL_2_LST flags_in.nc files
# (local files only) and emit one raw little-endian uint16 [rows][1500] sample
# per (month, latitude band) cell: the rank-1 granule, or the first backup
# (rank 2, then 3) when the better-ranked granule fails the day/content rule.
# Writes the sample index and a build summary.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mpc_sentinel3_slstr_lst_flags_cloud_in_test_bitmask_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"
export PYTHONDONTWRITEBYTECODE=1

python3 "$RECIPE_DIR/scripts/slstr_cloud.py" selftest
python3 "$RECIPE_DIR/scripts/slstr_cloud.py" build --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
