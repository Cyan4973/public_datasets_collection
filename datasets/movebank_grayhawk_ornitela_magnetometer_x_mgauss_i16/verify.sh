#!/usr/bin/env bash
# Independently re-parse the study CSV (hand-written quote-aware splitter + integer string arithmetic +
# calendar.timegm, not csv/Decimal/datetime), re-derive the row set, exclusions, every sample byte and
# every index statistic, and check floors, degeneracy, stray files and the manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="movebank_grayhawk_ornitela_magnetometer_x_mgauss_i16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/grayhawk_mag.py" check-meta --data-root "$DATA_ROOT"
python3 -I "$RECIPE_DIR/scripts/grayhawk_mag.py" verify --data-root "$DATA_ROOT" --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
