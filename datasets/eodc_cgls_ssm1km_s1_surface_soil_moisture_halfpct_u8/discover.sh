#!/usr/bin/env bash
# Documentation of how sources.tsv was resolved (NOT run by download/build).
#
# Pages through the anonymous Swift container listing of the EODC mirror of
# CGLS SSM1km (objectstore.eodc.eu:2222, marker paging, 1000 names per page,
# ~5 pages, ~0.9 MB of JSON), then applies the fixed selection rules of
# scripts/select_items.py and compares the result with the pinned
# sources.tsv. Output goes to $DISCOVER_DIR (default
# /tmp/autocollect/<id>/discover), never into the recipe or DATA_DIR.
#
# Listing used for the pinned sources.tsv (2026-12-23): 4,158 objects,
# 511,861,099 bytes; V1.1.1 3,826 objects (479,927,659 bytes, 52 tiles,
# 89 dates 2019-04-10..2022-04-04), V1.0.1 196 (2018-12..2019-02),
# V1.1.2 136 (3 dates). The STAC API
# (https://stac.eodc.eu/api/v1/collections/CGLS_SSM_1KM/items) lists the same
# objects as item assets (numberMatched 4,136 at scouting time); the Swift
# listing is used because it also carries the object MD5 and size.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="eodc_cgls_ssm1km_s1_surface_soil_moisture_halfpct_u8"
OUT="${DISCOVER_DIR:-/tmp/autocollect/$DATASET_ID/discover}"
BASE="https://objectstore.eodc.eu:2222/swift/v1/AUTH_68e13833a1624f43ba2cac01376a18af/cgls_ssm_1km/"
mkdir -p "$OUT"
rm -f "$OUT"/listing_*.json

marker=""
page=0
while :; do
  f="$OUT/listing_$(printf %03d "$page").json"
  curl --fail --silent --show-error --max-time 120 --retry 5 --retry-delay 5 \
    -o "$f" "${BASE}?format=json&limit=1000&marker=${marker}"
  n="$(python3 -I -c 'import json,sys;print(len(json.load(open(sys.argv[1]))))' "$f")"
  echo "page $page: $n names"
  if [[ "$n" = "0" ]]; then rm -f "$f"; break; fi
  marker="$(python3 -I -c 'import json,sys,urllib.parse;print(urllib.parse.quote(json.load(open(sys.argv[1]))[-1]["name"],safe=""))' "$f")"
  page=$((page + 1))
done

python3 -I "$RECIPE_DIR/scripts/select_items.py" "$OUT"/listing_*.json > "$OUT/sources.generated.tsv"
if cmp -s "$OUT/sources.generated.tsv" "$RECIPE_DIR/sources.tsv"; then
  echo "sources.tsv is reproduced exactly by the current listing"
else
  echo "current listing selects a different set than the pinned sources.tsv:"
  diff "$RECIPE_DIR/sources.tsv" "$OUT/sources.generated.tsv" | head -20 || true
fi
