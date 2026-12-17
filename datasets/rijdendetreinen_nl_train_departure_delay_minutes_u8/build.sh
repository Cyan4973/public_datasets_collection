#!/usr/bin/env bash
# Build one uint8 sample per monthly train-archive file: 'Stop:Departure delay'
# (whole minutes) of every kept rail stop, in publisher file order.
# Local files only.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
DATASET_ID="rijdendetreinen_nl_train_departure_delay_minutes_u8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"
[[ -f "$DATA_ROOT/downloads/$DATASET_ID/download_inventory.tsv" ]] || { echo "run download.sh first"; exit 1; }
python3 -I "$SCRIPT_DIR/scripts/rdt_delay.py" build "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
