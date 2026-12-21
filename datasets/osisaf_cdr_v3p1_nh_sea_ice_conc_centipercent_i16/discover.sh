#!/usr/bin/env bash
# Documents how file_list.tsv was resolved (not part of the download path).
#  1. fetch the 396 monthly THREDDS catalog.xml pages 1988-01..2020-12
#  2. pick, per month, the first available NH daily file on days 1..14 (slot a)
#     and on days 15..end (slot b)  -> 792 files
#  3. HEAD every selected file for its exact Content-Length / Last-Modified
#  4. write file_list.tsv into the recipe directory
# Metadata only (catalog pages and HEAD requests, ~10 MB of XML).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="osisaf_cdr_v3p1_nh_sea_ice_conc_centipercent_i16"
OUT="${DISCOVER_DIR:-/tmp/autocollect/$DATASET_ID/discover}"
CATALOG_BASE="https://thredds.met.no/thredds/catalog/osisaf/met.no/reprocessed/ice/conc_450a1_files"
FILE_BASE="https://thredds.met.no/thredds/fileServer/osisaf/met.no/reprocessed/ice/conc_450a1_files"
PY="$RECIPE_DIR/scripts/osisaf_sic.py"
mkdir -p "$OUT/catalogs" "$OUT/headers"

cfg="$OUT/catalogs.cfg"
: > "$cfg"
for y in $(seq 1988 2020); do
  for m in 01 02 03 04 05 06 07 08 09 10 11 12; do
    [ -s "$OUT/catalogs/$y$m.xml" ] && continue
    printf 'url = "%s/%s/%s/catalog.xml"\noutput = "%s/catalogs/%s%s.xml"\n' "$CATALOG_BASE" "$y" "$m" "$OUT" "$y" "$m" >> "$cfg"
  done
done
if [ -s "$cfg" ]; then
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --max-time 120 \
    --parallel --parallel-max 8 --config "$cfg"
fi

python3 -I "$PY" select --catalogs "$OUT/catalogs" --out "$OUT/selection.tsv"

# curl 7.76 has no per-transfer dump-header in --parallel mode: one HEAD per process.
while IFS=$'\t' read -r date slot rel; do
  name="$(basename "$rel")"
  [ -s "$OUT/headers/$name.txt" ] && continue
  printf '%s/%s\n%s/headers/%s.txt\n' "$FILE_BASE" "$rel" "$OUT" "$name"
done < "$OUT/selection.tsv" | xargs -r -d '\n' -n 2 -P 8 sh -c \
  'curl --fail --silent --show-error --location --head --retry 5 --retry-delay 3 --max-time 60 -o "$2.part" "$1" && mv "$2.part" "$2"' _

python3 -I "$PY" pin --selection "$OUT/selection.tsv" --headers "$OUT/headers" --out "$RECIPE_DIR/file_list.tsv"
