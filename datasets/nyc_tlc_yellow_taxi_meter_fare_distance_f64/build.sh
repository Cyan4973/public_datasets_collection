#!/usr/bin/env bash
# Build nyc_tlc_yellow_taxi_meter_fare_distance_f64 from local files only:
# decode the downloaded fare_amount / trip_distance column chunks of each
# pinned month and write one little-endian float64 sample per month per series
# (stored Parquet DOUBLE bits, file row order, nulls skipped and counted),
# plus index/<id>/samples.jsonl.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nyc_tlc_yellow_taxi_meter_fare_distance_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

while IFS=$'\t' read -r month size etag flen fsha nrows nrg fare_b dist_b; do
  case "$month" in ''|'#'*) continue ;; esac
  mark="$DOWNLOAD_DIR/$month/.complete"
  if [ ! -f "$mark" ] || [ "$(cat "$mark")" != "$month $etag $fsha $fare_b $dist_b" ]; then
    echo "ERROR: $month is not downloaded (run download.sh first)"; exit 1
  fi
done < "$RECIPE_DIR/resources.tsv"

rm -rf "$DATA_ROOT/samples/$DATASET_ID" "$DATA_ROOT/index/$DATASET_ID"
python3 -I -B "$RECIPE_DIR/scripts/tlc.py" build "$RECIPE_DIR/resources.tsv" "$DATA_ROOT" "$DATASET_ID"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
