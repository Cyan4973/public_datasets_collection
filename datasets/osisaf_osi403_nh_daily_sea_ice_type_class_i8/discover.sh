#!/usr/bin/env bash
# Documents how file_list.tsv was resolved (not part of the download path).
#  1. fetch the monthly THREDDS catalog.xml pages 2005-03..2026-11
#  2. keep only urlPath entries named ice_type_nh_polstere-100_multi_YYYYMMDD1200.nc
#     (SH files and any other grid/name variants are ignored) and pick, per month,
#     the first available day in 1..14 (slot a) and in 15..end (slot b)
#  3. fetch each selected file's DAS (attribute text, ~6 KB) and check product id,
#     version, flag_values, _FillValue, start_date and projection
#  4. write file_list.tsv (date, slot, rel_path, product_id, product_version,
#     catalog modified date, catalog size) into the recipe directory
# Metadata only (~8 MB of XML + ~3 MB of DAS text).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="osisaf_osi403_nh_daily_sea_ice_type_class_i8"
OUT="${DISCOVER_DIR:-/tmp/autocollect/$DATASET_ID/discover}"
CATALOG_BASE="https://thredds.met.no/thredds/catalog/osisaf/met.no/ice/type"
DAP_BASE="https://thredds.met.no/thredds/dodsC/osisaf/met.no/ice/type"
PY="$RECIPE_DIR/scripts/osi403.py"
mkdir -p "$OUT/catalogs" "$OUT/das"

cfg="$OUT/catalogs.cfg"
: > "$cfg"
for y in $(seq 2005 2026); do
  for m in 01 02 03 04 05 06 07 08 09 10 11 12; do
    [ "$y$m" -lt 200503 ] && continue
    [ "$y$m" -gt 202611 ] && continue
    [ -s "$OUT/catalogs/$y$m.xml" ] && continue
    printf 'url = "%s/%s/%s/catalog.xml"\noutput = "%s/catalogs/%s%s.xml"\n' "$CATALOG_BASE" "$y" "$m" "$OUT" "$y" "$m" >> "$cfg"
  done
done
if [ -s "$cfg" ]; then
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --max-time 120 \
    --parallel --parallel-max 4 --config "$cfg"
fi

python3 -I "$PY" select --catalogs "$OUT/catalogs" --out "$OUT/selection.tsv"

cfg="$OUT/das.cfg"
: > "$cfg"
while IFS=$'\t' read -r date slot rel _modified _size; do
  [ -s "$OUT/das/$date.das" ] && continue
  printf 'url = "%s/%s.das"\noutput = "%s/das/%s.das"\n' "$DAP_BASE" "$rel" "$OUT" "$date" >> "$cfg"
done < "$OUT/selection.tsv"
if [ -s "$cfg" ]; then
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --max-time 120 \
    --parallel --parallel-max 4 --config "$cfg"
fi

python3 -I "$PY" pin --selection "$OUT/selection.tsv" --das "$OUT/das" --out "$RECIPE_DIR/file_list.tsv"
sha256sum "$RECIPE_DIR/file_list.tsv"
