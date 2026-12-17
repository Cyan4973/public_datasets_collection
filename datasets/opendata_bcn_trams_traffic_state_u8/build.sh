#!/usr/bin/env bash
# Build per-section-month uint8 estatActual samples from the locally
# downloaded Open Data BCN TRAMS monthly CSVs (local files only).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="opendata_bcn_trams_traffic_state_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

# Remove previous generated output so stale samples never survive a rebuild.
rm -rf "$DATA_ROOT/samples/$DATASET_ID" "$DATA_ROOT/index/$DATASET_ID" "$DATA_ROOT/filtered/$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/trams_build.py" \
  --sources "$RECIPE_DIR/sources.tsv" \
  --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
