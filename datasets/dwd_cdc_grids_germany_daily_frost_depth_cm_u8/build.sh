#!/usr/bin/env bash
# Build one uint8 sample per daily frost-depth grid from the local archives only.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
DATASET_ID="dwd_cdc_grids_germany_daily_frost_depth_cm_u8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
mkdir -p "$LOG_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

[[ -f "$DL_DIR/plan.tsv" && -f "$DL_DIR/download_inventory.tsv" ]] || { echo "run download.sh first"; exit 1; }
# Archives must still match the sha256 recorded by download.sh.
tail -n +2 "$DL_DIR/download_inventory.tsv" | while IFS=$'\t' read -r name _size sha _rest; do
  echo "$sha  $DL_DIR/archives/$name"
done | sha256sum -c --quiet -

python3 -I "$SCRIPT_DIR/scripts/build_frost.py" "$DATA_ROOT" "$DL_DIR/plan.tsv"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
