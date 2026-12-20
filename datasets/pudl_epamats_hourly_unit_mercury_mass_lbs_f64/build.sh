#!/usr/bin/env bash
# Build pudl_epamats_hourly_unit_mercury_mass_lbs_f64 from the pinned local
# column chunks only (no network): decode six Parquet columns per row group,
# keep hours with hg_mass_measurement_code == 'Measured' and a non-null finite
# hg_mass_lbs, group them by (plant_id_epa, emissions_unit_id_epa, year), order
# each unit-year by operating_datetime_utc, drop unit-years with < 1,000 kept
# hours, a constant value, or one value covering >= 50% of the hours, and write
# one little-endian float64 sample per emissions-unit-year.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="pudl_epamats_hourly_unit_mercury_mass_lbs_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

if [ ! -f "$DOWNLOAD_DIR/.complete" ]; then
  echo "ERROR: downloads not present/validated; run download.sh first"; exit 1
fi

python3 -I -B "$RECIPE_DIR/scripts/selftest_matspq.py"

rm -rf "$DATA_ROOT/samples/$DATASET_ID" "$DATA_ROOT/index/$DATASET_ID" "$DATA_ROOT/filtered/$DATASET_ID"
mkdir -p "$DATA_ROOT/samples/$DATASET_ID" "$DATA_ROOT/index/$DATASET_ID" "$DATA_ROOT/filtered/$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/mats.py" build \
  --resources "$RECIPE_DIR/resources.tsv" \
  --downloads "$DOWNLOAD_DIR/chunks" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
