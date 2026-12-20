#!/usr/bin/env bash
# Build pudl_vcerare_county_hourly_solar_pv_capacity_factor_f64 from the pinned
# local column chunks only (no network): decode six Parquet columns of the 274
# row groups covering report year 2023, keep rows with report_year == 2023,
# group them by place (state, place_name), order each place-year by
# hour_of_year (exactly 1..8760 required), drop place-years with a null,
# NaN/inf or negative capacity factor, a constant profile or one value covering
# >= 80% of the hours, drop exact-duplicate profiles (places sharing HRRR
# cells), and write one little-endian float64 sample per place-year.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="pudl_vcerare_county_hourly_solar_pv_capacity_factor_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

if [ ! -f "$DOWNLOAD_DIR/.complete" ]; then
  echo "ERROR: downloads not present/validated; run download.sh first"; exit 1
fi

python3 -I -B "$RECIPE_DIR/scripts/selftest_vcepq.py"

rm -rf "$DATA_ROOT/samples/$DATASET_ID" "$DATA_ROOT/index/$DATASET_ID" "$DATA_ROOT/filtered/$DATASET_ID"
mkdir -p "$DATA_ROOT/samples/$DATASET_ID" "$DATA_ROOT/index/$DATASET_ID" "$DATA_ROOT/filtered/$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/vce.py" build \
  --resources "$RECIPE_DIR/resources.tsv" \
  --downloads "$DOWNLOAD_DIR/chunks" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
