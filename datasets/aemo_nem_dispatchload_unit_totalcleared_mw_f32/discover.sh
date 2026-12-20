#!/usr/bin/env bash
# Metadata-only discovery: list each month's MMSDM DATA/ directory on nemweb and
# record every DISPATCHLOAD file part (legacy PUBLIC_DVD_DISPATCHLOAD_* or
# PUBLIC_ARCHIVE#DISPATCHLOAD#FILEnn#*) with its listed size. The output TSV was
# used to pin scripts/resources.tsv.
# Usage: discover.sh OUT_TSV [FIRST_YYYYMM LAST_YYYYMM]
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:?output tsv path}"
FIRST="${2:-202512}"
LAST="${3:-202611}"
BASE="https://nemweb.com.au/Data_Archive/Wholesale_Electricity/MMSDM"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
: > "$OUT.part"
ym="$FIRST"
while [ "$ym" -le "$LAST" ]; do
  y="${ym:0:4}"; m="${ym:4:2}"
  url="$BASE/$y/MMSDM_${y}_${m}/MMSDM_Historical_Data_SQLLoader/DATA/"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
    --max-time 120 --output "$TMP/listing.html" "$url"
  python3 -I "$RECIPE_DIR/scripts/parse_listing.py" "$TMP/listing.html" "$ym" >> "$OUT.part"
  if [ "$m" = "12" ]; then ym="$((y + 1))01"; else ym="$y$(printf '%02d' $((10#$m + 1)))"; fi
done
mv "$OUT.part" "$OUT"
echo "discovered $(wc -l < "$OUT") DISPATCHLOAD file parts, $(awk -F'\t' '{s+=$4} END {print s}' "$OUT") bytes"
