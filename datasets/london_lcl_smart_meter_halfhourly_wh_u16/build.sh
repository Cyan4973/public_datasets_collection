#!/usr/bin/env bash
# Build one uint16 Wh half-hourly sample per Std-tariff LCL household from the
# locally downloaded 'Partitioned LCL Data.zip'. No network access.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="london_lcl_smart_meter_halfhourly_wh_u16"
ZIP="$DATA_ROOT/downloads/$DATASET_ID/Partitioned_LCL_Data.zip"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

if [ ! -f "$ZIP" ] || [ "$(stat -c %s "$ZIP")" != "795722689" ]; then
  echo "FATAL: $ZIP missing or incomplete; run download.sh" >&2
  exit 1
fi
python3 -I "$RECIPE_DIR/scripts/lcl_build.py" --data-root "$DATA_ROOT" --zip "$ZIP" --pinned "$RECIPE_DIR/members.tsv"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
