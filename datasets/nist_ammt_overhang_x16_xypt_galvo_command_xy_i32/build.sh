#!/usr/bin/env bash
# Build int32 commanded galvo X/Y samples (nm) from the local XYPT members only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nist_ammt_overhang_x16_xypt_galvo_command_xy_i32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1
mkdir -p "$LOG_DIR" "$DATA_ROOT/filtered/$DATASET_ID"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/selftest.py" "$DATA_ROOT/filtered/$DATASET_ID/selftest"
n=$(find "$DATA_ROOT/downloads/$DATASET_ID/members" -maxdepth 1 -name 'XYPT_L*.member' 2>/dev/null | wc -l)
[[ "$n" == 50 ]] || { echo "FATAL: expected 50 XYPT members, found $n; run download.sh" >&2; exit 1; }
python3 -I "$RECIPE_DIR/scripts/build.py" "$DATA_ROOT" "$RECIPE_DIR"
echo "[$(date -Is)] build done"
