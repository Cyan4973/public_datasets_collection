#!/usr/bin/env bash
# Independently re-derive every sample from the local CSVs and check index + manifest totals.
set -euo pipefail

DATASET_ID="marine_ie_intgn_tide_gauge_water_level_mm_i16"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date -u +%Y%m%dT%H%M%SZ)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -u -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/intgn_verify.py" \
  --data-root "$DATA_ROOT" \
  --plan "$RECIPE_DIR/scripts/station_years.tsv" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -u -Is)] verify done dataset=$DATASET_ID"
