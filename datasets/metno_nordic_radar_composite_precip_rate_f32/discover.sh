#!/usr/bin/env bash
# Documents how file_list.tsv was resolved (not part of the download path).
#  1. fetch the 60 monthly THREDDS catalog.xml pages 2021-01..2025-12 of
#     remotesensing/reflectivity-nordic
#  2. per month, take the daily file of the 15th; it must be the
#     nordiclcc-1000 composite product (no laea-yrwms grid files)
#  3. for each selected file fetch the OPeNDAP .ascii time axis (288 Int32
#     epochs) and the .das attributes
#  4. pin, per file, the time index whose epoch is exactly 12:00:00 UTC of the
#     15th, the catalog dataSize/modified stamps and mosaic_info
#     nodes/missing_nodes, into file_list.tsv in the recipe directory
# Metadata only (~180 small sequential requests; the server asks for no
# parallel sessions).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="metno_nordic_radar_composite_precip_rate_f32"
OUT="${DISCOVER_DIR:-/tmp/autocollect/$DATASET_ID/discover}"
CATALOG_BASE="https://thredds.met.no/thredds/catalog/remotesensing/reflectivity-nordic"
DAP_BASE="https://thredds.met.no/thredds/dodsC/remotesensing/reflectivity-nordic"
PRODUCT="yrwms-nordic.mos.pcappi-0-dbz.noclass-clfilter-novpr-clcorr-block.nordiclcc-1000"
PY="$RECIPE_DIR/scripts/metno_radar.py"
mkdir -p "$OUT/catalogs" "$OUT/times" "$OUT/das"

fetch() {  # url out
  [ -s "$2" ] && return 0
  curl --fail --silent --show-error --location --retry 5 --retry-delay 5 \
    --max-time 120 -o "$2.part" "$1"
  mv "$2.part" "$2"
}

for y in 2021 2022 2023 2024 2025; do
  for m in 01 02 03 04 05 06 07 08 09 10 11 12; do
    fetch "$CATALOG_BASE/$y/$m/catalog.xml" "$OUT/catalogs/$y$m.xml"
    name="$PRODUCT.${y}${m}15.nc"
    if ! grep -q "name=\"$name\"" "$OUT/catalogs/$y$m.xml"; then
      echo "missing $name in catalog $y/$m" >&2
      continue
    fi
    fetch "$DAP_BASE/$y/$m/$name.ascii?time" "$OUT/times/$name.txt"
    fetch "$DAP_BASE/$y/$m/$name.das" "$OUT/das/$name.das"
  done
done

python3 -I "$PY" pin --catalogs "$OUT/catalogs" --times "$OUT/times" \
  --das "$OUT/das" --out "$RECIPE_DIR/file_list.tsv"
sha256sum "$RECIPE_DIR/file_list.tsv"
