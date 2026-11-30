#!/usr/bin/env bash
# Resolve the pinned inventory (scripts/inventory.tsv): fetch the CEDA archive
# JSON listing of ESA CCI SM v09.2 COMBINED daily files for 2020 (which carries
# size and md5 per file), require exactly the 366 calendar days of 2020, and
# record date, file name, size and MD5.  Run once by the recipe author;
# download.sh does not need it.  The printed SHA-256 must be pinned in
# scripts/esacci_sm.py (INVENTORY_SHA256).
#
# Usage: bash discover.sh [LISTING_DIR]   (default /tmp/autocollect/esacci_sm_combined_daily_soil_moisture_f32/listing)
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LISTING_DIR="${1:-/tmp/autocollect/esacci_sm_combined_daily_soil_moisture_f32/listing}"
LISTING_URL="https://data.ceda.ac.uk/neodc/esacci/soil_moisture/data/daily_files/COMBINED/v09.2/2020?json"
mkdir -p "$LISTING_DIR"
out="$LISTING_DIR/v09.2_2020.json"
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
  --retry-all-errors --max-time 300 --output "$out.part" "$LISTING_URL"
mv "$out.part" "$out"

python3 "$RECIPE_DIR/scripts/esacci_sm.py" inventory --listing "$out" \
  --out "$RECIPE_DIR/scripts/inventory.tsv"
