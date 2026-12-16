#!/usr/bin/env bash
# Author-time discovery: list the anonymous OVH S3 bucket month by month for
# 2022-2025, then deterministically select the stratified ascent files and pin
# them (key, size, ETag/MD5) into sources.tsv. Not part of the download path.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="meteofrance_rs_hr_ascent_pressure_pa_i32"
DISC_DIR="$REPO_ROOT/$DATA_DIR/discovery/$DATASET_ID/listings"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
BUCKET="https://meteofrance.s3.sbg.io.cloud.ovh.net"
mkdir -p "$DISC_DIR" "$LOG_DIR"
exec > >(tee "$LOG_DIR/discover.latest.log") 2>&1
echo "[$(date -Is)] discover start"

for year in 2022 2023 2024 2025; do
  for month in 01 02 03 04 05 06 07 08 09 10 11 12; do
    prefix="data/OBS/RS/$year/$month/"
    marker=""
    page=0
    while :; do
      out="$DISC_DIR/${year}${month}.p${page}.xml"
      curl --globoff --fail --silent --show-error --retry 5 --retry-delay 3 \
        --max-time 120 --get --data-urlencode "prefix=$prefix" \
        ${marker:+--data-urlencode "marker=$marker"} \
        --output "$out" "$BUCKET/"
      grep -q '<ListBucketResult' "$out" || { echo "bad listing $out" >&2; exit 1; }
      if grep -q '<IsTruncated>true</IsTruncated>' "$out"; then
        marker="$(grep -o '<Key>[^<]*</Key>' "$out" | tail -1 | sed 's/<[^>]*>//g')"
        page=$((page + 1))
      else
        break
      fi
    done
    echo "listed $prefix pages=$((page + 1))"
  done
done

python3 -I "$RECIPE_DIR/scripts/rs_hr.py" select \
  --listing-dir "$DISC_DIR" --out "$RECIPE_DIR/sources.tsv"
echo "[$(date -Is)] discover done"
