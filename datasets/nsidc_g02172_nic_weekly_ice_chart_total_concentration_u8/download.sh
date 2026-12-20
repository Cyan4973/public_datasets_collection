#!/usr/bin/env bash
# Download every NIC weekly/biweekly total-concentration chart (*_tot.v0.bin)
# of NSIDC G02172 v1 from the official NOAA@NSIDC HTTPS archive.
# The file list comes from the Apache directory listing (never from
# constructed dates: missing dates return a 153-byte HTML 404 page).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nsidc_g02172_nic_weekly_ice_chart_total_concentration_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
CHART_DIR="$DOWNLOAD_DIR/charts"
mkdir -p "$LOG_DIR" "$CHART_DIR" "$DOWNLOAD_DIR/listing"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
LOG_FILE="$LOG_DIR/download.$RUN_TS.log"
exec > >(tee "$LOG_FILE" "$LOG_DIR/download.latest.log") 2>&1

echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

BASE_URL="${G02172_BASE_URL:-https://noaadata.apps.nsidc.org/NOAA/G02172}"
UA="openzl-public-datasets/1.0"
HELPER="$RECIPE_DIR/scripts/nic_chart.py"
LISTING="$DOWNLOAD_DIR/listing/weekly_index.html"
INVENTORY="$DOWNLOAD_DIR/inventory.tsv"
MISSING="$DOWNLOAD_DIR/missing.txt"

curl_common=(--globoff -fL --retry 5 --retry-all-errors --retry-delay 5
  --connect-timeout 30 --speed-limit 1024 --speed-time 120 -A "$UA")

echo "fetch listing url=$BASE_URL/weekly/"
curl "${curl_common[@]}" -sS -o "$LISTING.part" "$BASE_URL/weekly/"
mv "$LISTING.part" "$LISTING"
python3 -I "$HELPER" listing "$LISTING" "$INVENTORY"

# Validate anything already present (resume), then fetch what is missing.
python3 -I "$HELPER" validate "$CHART_DIR" "$INVENTORY" "$MISSING"

for round in 1 2 3 4; do
  n_missing="$(wc -l < "$MISSING" | tr -d ' ')"
  [ "$n_missing" -gt 0 ] || break
  echo "[$(date -Is)] round=$round fetching $n_missing charts"
  cfg="$DOWNLOAD_DIR/curl_round.cfg"
  : > "$cfg"
  while read -r name; do
    [ -n "$name" ] || continue
    printf 'url = "%s/weekly/%s"\noutput = "%s/%s.part"\n' "$BASE_URL" "$name" "$CHART_DIR" "$name" >> "$cfg"
  done < "$MISSING"
  # Individual transfer failures are tolerated here; validation below decides.
  curl "${curl_common[@]}" -sS -Z --parallel-max 4 -K "$cfg" || echo "curl round=$round exit=$? (continuing to validation)"
  python3 -I "$HELPER" validate "$CHART_DIR" "$INVENTORY" "$MISSING"
done

n_missing="$(wc -l < "$MISSING" | tr -d ' ')"
if [ "$n_missing" -ne 0 ]; then
  echo "FATAL: $n_missing charts still missing or invalid after retries:" >&2
  head -20 "$MISSING" >&2
  exit 1
fi
rm -f "$DOWNLOAD_DIR/curl_round.cfg"

python3 -I "$HELPER" sha256 "$CHART_DIR" "$INVENTORY" "$DOWNLOAD_DIR/charts_sha256.tsv"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$(ls "$CHART_DIR" | grep -c '_tot\.v0\.bin$')"
