#!/usr/bin/env bash
# Decode WQSF from the pinned Sentinel-3 OLCI OL_2_WFR wqsf.nc files (local
# files only) and emit one raw little-endian uint64 [rows][4865] sample per
# water-regime slot (rank-1 frame, or the first backup that passes the content
# rule), plus the sample index and a build summary.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mpc_sentinel3_olci_wfr_wqsf_flag_word_u64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"
export PYTHONDONTWRITEBYTECODE=1

python3 "$RECIPE_DIR/scripts/wqsf.py" selftest
python3 "$RECIPE_DIR/scripts/wqsf.py" build --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
