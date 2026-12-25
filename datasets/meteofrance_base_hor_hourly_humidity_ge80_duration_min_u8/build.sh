#!/usr/bin/env bash
# Build one uint8 sample per station (hourly DHUMI80 minutes, 2010-2019) by
# streaming the pinned decade .csv.gz files. Local files only.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="meteofrance_base_hor_hourly_humidity_ge80_duration_min_u8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"
[[ -f "$DATA_ROOT/downloads/$DATASET_ID/download_inventory.tsv" ]] || { echo "run download.sh first"; exit 1; }
python3 -I "$RECIPE_DIR/scripts/dhumi80.py" build "$DATA_ROOT" "$RECIPE_DIR"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
