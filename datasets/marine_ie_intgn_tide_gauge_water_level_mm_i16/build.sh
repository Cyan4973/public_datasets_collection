#!/usr/bin/env bash
# Build int16 little-endian mm samples (one per station-calendar-year) from local ERDDAP CSVs.
set -euo pipefail

DATASET_ID="marine_ie_intgn_tide_gauge_water_level_mm_i16"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date -u +%Y%m%dT%H%M%SZ)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -u -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

if [ -s "$DATA_ROOT/downloads/$DATASET_ID/collection_checksums.sha256" ]; then
  ( cd "$DATA_ROOT/downloads/$DATASET_ID" && sha256sum --quiet -c collection_checksums.sha256 )
  echo "download checksums ok"
fi

python3 -I "$RECIPE_DIR/scripts/intgn_build.py" build \
  --data-root "$DATA_ROOT" \
  --plan "$RECIPE_DIR/scripts/station_years.tsv"

echo "[$(date -u -Is)] build done dataset=$DATASET_ID"
