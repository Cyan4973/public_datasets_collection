#!/usr/bin/env bash
# Regenerate the pinned tables zip_archives.tsv and members.tsv from the live
# bucket (metadata only: one 64 KiB suffix range GET per yearly archive).
# Writes to $OUT_DIR (default /tmp/autocollect/<id>/discover); compare with the
# committed tables before replacing them.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="noaa_ufs_ngodas_cice6_restart_category_ice_area_aicen_f64"
BASE_URL="https://noaa-ufs-rnrmarine-pds.s3.amazonaws.com/ng-godas-1deg/3dvar/rst"
OUT_DIR="${OUT_DIR:-/tmp/autocollect/$DATASET_ID/discover}"
mkdir -p "$OUT_DIR/tails"
# The listing must show exactly the ten pinned yearly archives.
curl -fsS --max-time 60 "https://noaa-ufs-rnrmarine-pds.s3.amazonaws.com/?list-type=2&prefix=ng-godas-1deg/3dvar/rst/" \
  -o "$OUT_DIR/listing.xml"
grep -o '<Key>[^<]*</Key><LastModified>[^<]*</LastModified><ETag>[^<]*</ETag><Size>[0-9]*</Size>' "$OUT_DIR/listing.xml" \
  | sed 's/&quot;//g'
for year in 1979 1980 1985 1990 1995 2000 2005 2010 2015 2019; do
  curl -fsS --max-time 300 -r -65536 -D "$OUT_DIR/tails/$year.headers" -o "$OUT_DIR/tails/$year.tail" "$BASE_URL/$year.zip"
done
python3 -I "$RECIPE_DIR/scripts/cice_tool.py" discover --tails "$OUT_DIR/tails" \
  --archives-out "$OUT_DIR/zip_archives.tsv" --members-out "$OUT_DIR/members.tsv"
diff -q "$OUT_DIR/zip_archives.tsv" "$RECIPE_DIR/zip_archives.tsv" && diff -q "$OUT_DIR/members.tsv" "$RECIPE_DIR/members.tsv" \
  && echo "pinned tables are current"
