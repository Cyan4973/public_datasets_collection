#!/usr/bin/env bash
# Build one uint8 sample per station: sub-daily wind force on the Beaufort
# scale FK_TER (0..12) from 1936 on, DWD BAK and SYNOP-derived Klimaroutine
# periods only, three climate terms per day, -999 dropped. Local files only.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
DATASET_ID="dwd_cdc_subdaily_wind_force_beaufort_u8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"
[[ -f "$DATA_ROOT/downloads/$DATASET_ID/download_inventory.tsv" ]] || { echo "run download.sh first"; exit 1; }
python3 -I "$SCRIPT_DIR/scripts/fk.py" build "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
