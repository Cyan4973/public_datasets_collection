#!/usr/bin/env bash
# Author-time resolution of scripts/inventory.tsv (download.sh does not need it).
#
# 1. Fetch the CEDA archive JSON listing (name, size, md5 per file) of each
#    selected year directory of the Fire_cci MODIS v5.1 grid product.
# 2. Range-GET the first 32 KiB of each selected monthly file (netCDF-3
#    header plus the lat/lon axes), parse the header and record the
#    burned_area begin offset and vsize plus the SHA-256 of the 32 KiB head.
#
# Selection rule: all 12 months of the ten even years 2002, 2004, ..., 2020.
# The burned_area range SHA-256 column is written as PENDING; it was filled
# from the first verified download in the build phase (see README
# "Checksums"). The pinned inventory now requires it, so a regenerated
# inventory needs those digests merged in again before it can be pinned.
# The printed inventory SHA-256 must be pinned in scripts/firecci.py.
#
# Usage: bash discover.sh [WORK_DIR]  (default /tmp/autocollect/esacci_fire_modis_grid_burned_area_f32/discover)
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${1:-/tmp/autocollect/esacci_fire_modis_grid_burned_area_f32/discover}"
LIST_BASE="https://data.ceda.ac.uk/neodc/esacci/fire/data/burned_area/MODIS/grid/v5.1"
DAP_BASE="https://dap.ceda.ac.uk/neodc/esacci/fire/data/burned_area/MODIS/grid/v5.1"
mkdir -p "$WORK/listing" "$WORK/heads"

for y in 2002 2004 2006 2008 2010 2012 2014 2016 2018 2020; do
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 300 --output "$WORK/listing/y$y.json" "$LIST_BASE/$y?json"
  for m in 01 02 03 04 05 06 07 08 09 10 11 12; do
    out="$WORK/heads/$y$m.head"
    [ -s "$out" ] && [ "$(stat -c %s "$out")" = 32768 ] && continue
    curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
      --max-time 300 --range 0-32767 --output "$out.part" \
      "$DAP_BASE/$y/${y}${m}01-ESACCI-L4_FIRE-BA-MODIS-fv5.1.nc"
    mv "$out.part" "$out"
  done
done

python3 -I -B "$RECIPE_DIR/scripts/firecci.py" inventory --listing-dir "$WORK/listing" \
  --heads-dir "$WORK/heads" --out "$RECIPE_DIR/scripts/inventory.tsv"
