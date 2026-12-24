#!/usr/bin/env bash
# build for anssi_ascadv2_stm32f303_raw_power_traces_i8 (local files only).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="anssi_ascadv2_stm32f303_raw_power_traces_i8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

DL="$DATA_ROOT/downloads/$DATASET_ID"
[ -s "$DL/range_receipt.tsv" ] || { echo "FATAL: missing $DL/range_receipt.tsv; run download.sh" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/ascadv2_traces.py" selftest
python3 -I "$RECIPE_DIR/scripts/ascadv2_traces.py" build --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
