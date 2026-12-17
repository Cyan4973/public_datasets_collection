#!/usr/bin/env bash
# Fetch the 24 pinned BTS TranStats PREZIP monthly Reporting Carrier On-Time
# Performance zips (2023-01 .. 2024-12) listed in resources.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="bts_ontime_airport_month_taxi_out_minutes_u8"
BASE_URL="https://transtats.bts.gov/PREZIP"
PREFIX="On_Time_Reporting_Carrier_On_Time_Performance_1987_present"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-bts-ontime/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

sums_file="$DOWNLOAD_DIR/SHA256SUMS"
: > "$sums_file.part"
total=0
count=0
while IFS=$'\t' read -r month size last_modified sha; do
  case "$month" in ''|'#'*) continue ;; esac
  year="${month%_*}"
  mon="${month#*_}"
  name="${PREFIX}_${month}.zip"
  url="$BASE_URL/$name"
  out="$DOWNLOAD_DIR/$name"
  if [ -s "$out" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$size" ]; then
    echo "cache_hit $name"
  else
    rm -f "$out"
    if [ -s "$out.part" ] && [ "$(wc -c < "$out.part" | tr -d ' ')" -gt "$size" ]; then
      rm -f "$out.part"
    fi
    if [ -s "$out.part" ] && [ "$(wc -c < "$out.part" | tr -d ' ')" = "$size" ]; then
      echo "complete_partial $name"
    else
      echo "fetch $url expected_bytes=$size last_modified=\"$last_modified\""
      curl --fail --location --continue-at - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$out.part" "$url"
    fi
    mv "$out.part" "$out"
  fi
  actual="$(wc -c < "$out" | tr -d ' ')"
  if [ "$actual" != "$size" ]; then
    echo "FATAL: size mismatch for $name: expected=$size actual=$actual" >&2
    mv "$out" "$out.bad"
    exit 1
  fi
  if [ "$sha" = "-" ]; then sha=""; fi
  got_sha="$(sha256sum "$out" | cut -d' ' -f1)"
  if [ -n "$sha" ] && [ "$got_sha" != "$sha" ]; then
    echo "FATAL: sha256 mismatch for $name: expected=$sha actual=$got_sha" >&2
    mv "$out" "$out.bad"
    exit 1
  fi
  python3 -I "$RECIPE_DIR/scripts/validate_zip.py" "$out" "$year" "$mon" || {
    echo "FATAL: semantic validation failed for $name" >&2
    mv "$out" "$out.bad"
    exit 1
  }
  printf '%s  %s\n' "$got_sha" "$name" >> "$sums_file.part"
  echo "ok $name bytes=$actual sha256=$got_sha pinned_sha=${sha:-none}"
  total=$((total + actual))
  count=$((count + 1))
done < "$RECIPE_DIR/resources.tsv"

if [ "$count" != 24 ]; then
  echo "FATAL: expected 24 monthly zips, validated $count" >&2
  exit 1
fi
mv "$sums_file.part" "$sums_file"
echo "validated_zips=$count total_bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
