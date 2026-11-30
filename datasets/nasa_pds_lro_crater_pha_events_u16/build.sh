#!/usr/bin/env bash
# Build: decode the 48 local L0 prefixes into event-major [N x 6] uint16 samples.
# Uses only files under $DATA_DIR/downloads/nasa_pds_lro_crater_pha_events_u16/.
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pds_lro_crater_pha_events_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
python3 -I -B "$RECIPE_DIR/scripts/crater_l0.py"
python3 -I -B "$RECIPE_DIR/scripts/build.py" --data-root "$DATA_ROOT" --days "$RECIPE_DIR/days.tsv"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
