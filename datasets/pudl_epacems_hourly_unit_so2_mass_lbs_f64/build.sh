#!/usr/bin/env bash
# Build pudl_epacems_hourly_unit_so2_mass_lbs_f64 from the pinned local
# column-chunk spans only (no network): decode seven Parquet columns per row
# group, keep hours with so2_mass_measurement_code == 'Measured' and a
# non-null finite so2_mass_lbs, group them by (plant_id_epa,
# emissions_unit_id_epa, year) for reporting years 2018-2025, order each
# unit-year by operating_datetime_utc, apply the pre-declared unit-year policy
# (>= 1,000 kept hours; non-constant; >= 50% of hours with heat input; median
# SO2 rate >= 0.01 lb/mmBtu, which excludes the Appendix D default-rate regime;
# constant-rate persistence < 0.5, which excludes fuel-based calculated units;
# no value covering >= 50% of hours; >= 95% of kept values on the 0.1-lb
# reporting lattice, round(x, 1) == x) and write one little-endian float64
# sample per emissions-unit-year.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="pudl_epacems_hourly_unit_so2_mass_lbs_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

if [ ! -f "$DOWNLOAD_DIR/.complete" ]; then
  echo "ERROR: downloads not present/validated; run download.sh first"; exit 1
fi

python3 -I -B "$RECIPE_DIR/scripts/selftest_cemspq.py"

rm -rf "$DATA_ROOT/samples/$DATASET_ID" "$DATA_ROOT/index/$DATASET_ID" "$DATA_ROOT/filtered/$DATASET_ID"
mkdir -p "$DATA_ROOT/samples/$DATASET_ID" "$DATA_ROOT/index/$DATASET_ID" "$DATA_ROOT/filtered/$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/cems.py" build \
  --resources "$RECIPE_DIR/resources.tsv" \
  --downloads "$DOWNLOAD_DIR/chunks" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
