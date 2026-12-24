#!/usr/bin/env bash
# Build one float64 R1_DO_Torque sample per pinned UTC day from local downloads only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nrel_oedi_nso_trough_drive_torque_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I -B "$RECIPE_DIR/scripts/selftest_nso_pq.py"
[[ -f "$DATA_ROOT/downloads/$DATASET_ID/COMPLETE" ]] || { echo "FATAL: downloads incomplete; run download.sh" >&2; exit 1; }
python3 -I -B "$RECIPE_DIR/scripts/build.py" "$DATA_ROOT" "$RECIPE_DIR"
echo "[$(date -Is)] build done"
