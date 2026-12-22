#!/usr/bin/env bash
# Maintainer tool (not part of download/build): re-resolve resources.tsv from the
# live NOAA NODD bucket. Fetches S3 listings, consolidated metadata and the four
# small per-trajectory arrays (~170 KB) into a scratch directory, then pins every
# lat/lon chunk overlapping a selected trajectory by size + single-part MD5 ETag.
#   usage: bash discover.sh [scratch_dir]   (writes resources.tsv.new next to this script)
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${1:-/tmp/autocollect/noaa_gdp_hourly_drifter_trajectory_lat_f32/discover}"
B="https://noaa-oar-hourly-gdp-pds.s3.amazonaws.com"
P="latest/gdp-v2.01.1.zarr"
mkdir -p "$WORK"
C=(curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --max-time 120)
"${C[@]}" -o "$WORK/zmetadata.json" "$B/$P/.zmetadata"
"${C[@]}" -o "$WORK/list_root.xml" "$B/?list-type=2&prefix=$P/.z&max-keys=1000"
for v in lat lon rowsize location_type id end_date; do
  "${C[@]}" -o "$WORK/list_$v.xml" "$B/?list-type=2&prefix=$P/$v/&max-keys=1000"
done
for v in rowsize location_type id end_date; do
  "${C[@]}" -o "$WORK/${v}_0.bin" "$B/$P/$v/0"
done
python3 -I "$RECIPE_DIR/scripts/discover.py" "$WORK" > "$RECIPE_DIR/resources.tsv.new"
echo "wrote $RECIPE_DIR/resources.tsv.new; diff against resources.tsv before replacing it"
