#!/usr/bin/env bash
# Build uint16 whole-house mains power samples (+ uint32 auxiliary timestamp
# segments) from the locally fetched IDEAL ZIP member ranges. No network.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="edinburgh_ideal_household_mains_apparent_power_1hz_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/ideal_zip.py" check \
  --selection "$DATA_ROOT/downloads/$DATASET_ID/selection.tsv" --pinned "$RECIPE_DIR/members.tsv"
python3 -I "$RECIPE_DIR/scripts/ideal_build.py" --data-root "$DATA_ROOT" --pinned "$RECIPE_DIR/members.tsv"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
