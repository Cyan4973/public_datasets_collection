#!/usr/bin/env bash
# Documents how sources.tsv was resolved (run once by the recipe author on
# 2026-12-20; not part of download/build/verify). Lists the five year prefixes
# of the REACH L1C daily all-sensor CDFs on NASA's HelioCloud bucket, selects
# every 24th full-day file (40 keys), fetches the first 256 KiB of each
# selected object (If-Match on the listed ETag), keeps only files whose global
# UDL_Source is PROVISIONAL (29 keys; the 11 QUICKLOOK keys from 2025-04-29 on
# are dropped, see README) and pins the dose_rate byte range.
# Usage: bash discover.sh <scratch_dir>   (writes <scratch_dir>/sources.tsv)
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:?usage: discover.sh <scratch_dir>}"
BUCKET="https://gov-nasa-hdrl-data1.s3.amazonaws.com/"
PREFIX="spdf/cdaweb/data/reach/dosimeter/l1c/all"
mkdir -p "$OUT/listing" "$OUT/hdr"
for y in 2022 2023 2024 2025 2026; do
  curl -fsS --retry 5 --max-time 120 -o "$OUT/listing/$y.xml" \
    "${BUCKET}?list-type=2&prefix=$PREFIX/$y/"
done
python3 -I "$RECIPE_DIR/scripts/discover.py" select "$OUT"/listing/*.xml > "$OUT/selected.tsv"
while IFS=$'\t' read -r _date key _size etag; do
  f="$OUT/hdr/$(basename "$key")"
  [ -s "$f" ] || curl -fsS --retry 5 --max-time 120 -r 0-262143 -H "If-Match: \"$etag\"" \
    -o "$f" "$BUCKET$key"
done < "$OUT/selected.tsv"
python3 -I "$RECIPE_DIR/scripts/discover.py" pin "$OUT/selected.tsv" "$OUT/hdr" > "$OUT/sources.tsv"
wc -l "$OUT/sources.tsv"
