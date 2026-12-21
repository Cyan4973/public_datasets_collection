#!/usr/bin/env bash
# Local-only build: parse each pinned station-day CSV and emit the valid
# per-vehicle same-lane time gaps (field 15, ms) as raw uint32 LE samples.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="digitraffic_tms_lamraw_vehicle_time_gap_ms_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"
python3 -I "$RECIPE_DIR/scripts/lamraw_gap.py" selftest
python3 -I "$RECIPE_DIR/scripts/lamraw_gap.py" build \
  --data-root "$DATA_ROOT" --sources "$RECIPE_DIR/sources.tsv"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
