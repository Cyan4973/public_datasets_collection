#!/usr/bin/env bash
# Re-resolve sources.tsv from the live bucket, metadata only: every
# ListObjectsV2 page of laz/geoid12b/9635/ (18 pages), the 1.6 MB per-tile
# extent table, and ~30 per-tile STAC items (~14 KB each). Not part of the
# acceptance path; documents how the pinned tile list was produced
# (2026-12-16).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT_DIR="${1:-/tmp/autocollect/noaa_hawaii2018_spl100_lidar_gps_time_f64/discover}"
BASE="https://noaa-nos-coastal-lidar-pds.s3.amazonaws.com"
PREFIX="laz/geoid12b/9635/"
mkdir -p "$OUT_DIR/pages" "$OUT_DIR/stac"
rm -f "$OUT_DIR"/pages/page*.xml

next_page=""
page=0
while :; do
  page=$((page + 1))
  if [[ -z "$next_page" ]]; then
    curl -fsS --max-time 120 -o "$OUT_DIR/pages/page$page.xml" "$BASE/?list-type=2&prefix=$PREFIX"
  else
    curl -fsS --max-time 120 -o "$OUT_DIR/pages/page$page.xml" -G "$BASE/" \
      --data-urlencode "list-type=2" --data-urlencode "prefix=$PREFIX" \
      --data-urlencode "continuation-token=$next_page"
  fi
  next_page="$(sed -n 's:.*<NextContinuationToken>\(.*\)</NextContinuationToken>.*:\1:p' "$OUT_DIR/pages/page$page.xml")"
  [[ -n "$next_page" ]] || break
done
echo "listing pages=$page"

curl -fsS --max-time 120 -o "$OUT_DIR/minmax.csv" "$BASE/${PREFIX}minmax_2018_big_island_m9635.csv"
python3 -I "$RECIPE_DIR/scripts/discover_sources.py" "$OUT_DIR/pages" "$OUT_DIR/minmax.csv" \
  "$OUT_DIR/stac" "$OUT_DIR/sources.tsv" --candidates "$OUT_DIR/candidates.txt"
while read -r name; do
  [[ -s "$OUT_DIR/stac/$name.json" ]] || \
    curl -fsS --max-time 60 -o "$OUT_DIR/stac/$name.json" "$BASE/${PREFIX}stac/$name.json"
done < "$OUT_DIR/candidates.txt"
python3 -I "$RECIPE_DIR/scripts/discover_sources.py" "$OUT_DIR/pages" "$OUT_DIR/minmax.csv" \
  "$OUT_DIR/stac" "$OUT_DIR/sources.tsv"
echo "compare: diff $OUT_DIR/sources.tsv $RECIPE_DIR/sources.tsv (sha256 is filled only in the pinned copy)"
