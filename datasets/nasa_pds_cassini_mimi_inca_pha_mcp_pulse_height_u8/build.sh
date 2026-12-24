#!/usr/bin/env bash
# Build: decode the 60 local INCA PHA daily CSVs into one raw uint8 sample per
# day for Pulse_Height_Front and one for Pulse_Height_Rear ('sci' rows, stored
# order). Uses only files under $DATA_DIR/downloads/<id>/.
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pds_cassini_mimi_inca_pha_mcp_pulse_height_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
python3 -I -B "$RECIPE_DIR/scripts/inca_pha.py" selftest
python3 -I -B "$RECIPE_DIR/scripts/build.py" --data-root "$DATA_ROOT" --days "$RECIPE_DIR/days.tsv"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
