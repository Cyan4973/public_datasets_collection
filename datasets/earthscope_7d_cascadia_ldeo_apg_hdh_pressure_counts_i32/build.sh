#!/usr/bin/env bash
# Decode the chosen 7D HDH station-days (local files only) into one
# little-endian int32 sample per complete UTC station-day plus the index.
set -euo pipefail

DATASET_ID="earthscope_7d_cascadia_ldeo_apg_hdh_pressure_counts_i32"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

[[ -s "$DL_DIR/chosen.tsv" ]] || { echo "missing $DL_DIR/chosen.tsv; run download.sh first" >&2; exit 1; }
python3 -I "$RECIPE_DIR/scripts/apg.py" selftest
python3 -I "$RECIPE_DIR/scripts/apg.py" check-station --listing "$DL_DIR/7d_hdh_channels.txt" --selection "$RECIPE_DIR/selection.tsv"
python3 -I "$RECIPE_DIR/scripts/apg.py" build \
  --selection "$RECIPE_DIR/selection.tsv" \
  --downloads "$DL_DIR" \
  --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
