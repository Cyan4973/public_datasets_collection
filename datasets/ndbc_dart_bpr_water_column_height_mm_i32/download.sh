#!/usr/bin/env bash
# Download the pinned NDBC DART historical station-year files listed in
# sources.tsv (1,149 files, 144,770,312 bytes) and validate every payload:
# exact pinned byte size, gzip integrity, ASCII text, DART BPR header.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="ndbc_dart_bpr_water_column_height_mm_i32"
BASE_URL="${NDBC_DART_BASE_URL:-https://www.ndbc.noaa.gov/data/historical/dart}"
DISCLAIMER_URL="https://www.weather.gov/disclaimer"
SOURCES="$RECIPE_DIR/sources.tsv"
DOWNLOAD_DIR="$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
UA="openzl-public-datasets-ndbc-dart/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID base=$BASE_URL"

# License evidence (NWS-wide public-domain statement). Informational only:
# a failure here is logged but does not abort the data download.
if curl --fail --silent --show-error --location --max-time 60 --retry 3 \
    --user-agent "$UA" --output "$DOWNLOAD_DIR/weather_gov_disclaimer.html.part" "$DISCLAIMER_URL"; then
  mv "$DOWNLOAD_DIR/weather_gov_disclaimer.html.part" "$DOWNLOAD_DIR/weather_gov_disclaimer.html"
  if tr -s ' \n\t' ' ' < "$DOWNLOAD_DIR/weather_gov_disclaimer.html" | grep -qi "in the public domain"; then
    echo "license_evidence=ok url=$DISCLAIMER_URL"
  else
    echo "WARNING: disclaimer page fetched but public-domain phrase not found"
  fi
else
  rm -f "$DOWNLOAD_DIR/weather_gov_disclaimer.html.part"
  echo "WARNING: could not fetch $DISCLAIMER_URL (license evidence recorded in README/manifest)"
fi

total=0
fetched=0
cached=0
while IFS=$'\t' read -r name station year size etag; do
  [ "$name" = "file_name" ] && continue
  [ -z "$name" ] && continue
  total=$((total + 1))
  out="$DOWNLOAD_DIR/$name"
  if [ -f "$out" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$size" ]; then
    cached=$((cached + 1))
    continue
  fi
  rm -f "$out"
  part="$out.part"
  if [ -f "$part" ] && [ "$(wc -c < "$part" | tr -d ' ')" -gt "$size" ]; then
    rm -f "$part"
  fi
  if [ ! -f "$part" ] || [ "$(wc -c < "$part" | tr -d ' ')" != "$size" ]; then
    curl --fail --silent --show-error --location --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$part" "$BASE_URL/$name" < /dev/null
  fi
  actual="$(wc -c < "$part" | tr -d ' ')"
  if [ "$actual" != "$size" ]; then
    echo "FATAL: size mismatch for $name expected=$size actual=$actual" >&2
    exit 1
  fi
  if ! gzip -t "$part" 2>/dev/null; then
    echo "FATAL: $name is not a valid gzip stream" >&2
    rm -f "$part"
    exit 1
  fi
  mv "$part" "$out"
  fetched=$((fetched + 1))
  if [ $((fetched % 100)) -eq 0 ]; then
    echo "progress fetched=$fetched cached=$cached seen=$total"
  fi
done < "$SOURCES"
echo "transfer_done files=$total fetched=$fetched cached=$cached"

python3 -I "$RECIPE_DIR/scripts/dart_bpr.py" validate \
  --repo-root "$REPO_ROOT" --data-dir "$DATA_DIR" --sources "$SOURCES"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
