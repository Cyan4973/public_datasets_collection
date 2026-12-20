#!/usr/bin/env bash
# Build one uint8 sample per station: hourly WMO cloud genus code of the lowest
# reported layer (V_S1_CS; 0..9, -1 -> 254, -999 -> 255) over the station's
# longest contiguous run of qualifying 1991+ observer years. Local files only.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
DATASET_ID="dwd_cdc_hourly_cloud_layer1_genus_code_u8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"
[[ -f "$DATA_ROOT/downloads/$DATASET_ID/download_inventory.tsv" ]] || { echo "run download.sh first"; exit 1; }
python3 -I "$SCRIPT_DIR/scripts/cs.py" build "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
