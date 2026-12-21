#!/usr/bin/env bash
# Build one little-endian int16 sample per (eegfmriNF run, selected scalp
# electrode) of OpenNeuro ds002336 XP1, from local downloads only.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="openneuro_ds002336_xp1_inscanner_eeg_tr_epoch_i16"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_dir=$DATA_DIR"
python3 -I "$RECIPE_DIR/scripts/bv_eeg.py" selftest
python3 -I "$RECIPE_DIR/scripts/bv_eeg.py" build --recipe-dir "$RECIPE_DIR" --data-dir "$DATA_DIR"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
