#!/usr/bin/env bash
# Resolve the nested daily FPPMW / FPPMW_2 members to range-fetch from the pinned
# weekly AEMO ARCHIVE zips, and write scripts/members.tsv.
#
# Only small metadata requests: the ARCHIVE directory listing (for the weekly zip
# sizes) and the last 64 KiB of each weekly zip (its central directory).
# Run once by the recipe author on 2026-12-16; download.sh uses the frozen TSV.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
UA="openzl-public-datasets-aemo-fpp/1.0"
BASE="https://nemweb.com.au/Reports/ARCHIVE/FPPDAILY"
FIRST_FILE_DATE="20261115"   # trading day 2026-11-14 (file dated D covers trading day D-1)
LAST_FILE_DATE="20261203"    # trading day 2026-12-02
WEEKLY=(
  PUBLIC_NEXT_DAY_FPPMW_20261115.zip
  PUBLIC_NEXT_DAY_FPPMW_20261122.zip
  PUBLIC_NEXT_DAY_FPPMW_20261129.zip
  PUBLIC_NEXT_DAY_FPPMW_2_20261113.zip
  PUBLIC_NEXT_DAY_FPPMW_2_20261120.zip
  PUBLIC_NEXT_DAY_FPPMW_2_20261127.zip
)

TMP="$(mktemp -d /tmp/aemo_fpp_discover.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT
curl --fail --silent --show-error --location --max-time 120 --user-agent "$UA" \
  --output "$TMP/listing.html" "$BASE/"

: > "$TMP/tails.tsv"
for w in "${WEEKLY[@]}"; do
  size="$(grep -o "[0-9]\+ <A HREF=\"/Reports/ARCHIVE/FPPDAILY/$w\"" "$TMP/listing.html" | awk '{print $1}')"
  [ -n "$size" ] || { echo "FATAL: $w not in ARCHIVE listing" >&2; exit 1; }
  curl --fail --silent --show-error --location --max-time 120 --user-agent "$UA" \
    --range "-65536" --output "$TMP/$w.tail" "$BASE/$w"
  printf '%s\t%s\t%s\n' "$w" "$size" "$TMP/$w.tail" >> "$TMP/tails.tsv"
done

python3 -I "$RECIPE_DIR/scripts/parse_cd.py" --first-file-date "$FIRST_FILE_DATE" \
  --last-file-date "$LAST_FILE_DATE" --out "$RECIPE_DIR/scripts/members.tsv" < "$TMP/tails.tsv"
echo "wrote $RECIPE_DIR/scripts/members.tsv"
