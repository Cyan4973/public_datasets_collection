#!/usr/bin/env bash
# Documentation of how sources.tsv was produced (not part of download/build).
#
# 1. Fetch the Apache listings of mosaic_lidar_archive/{Snow1,ROV,RS,met}/ and
#    of every <project>.RiSCAN/lasfiles/ directory (48 projects, 306
#    'ScanPosNNN - SINGLESCANS - YYMMDD_HHMMSS.las' files on 2026-12-16).
# 2. scripts/mosaic_tls.py plan: per RiSCAN project, the LAS with the lowest
#    ScanPos number (URL percent-encoded; names contain spaces).
# 3. Range-GET bytes 0-2047 of each planned LAS (LAS 1.4 header + VLRs; the
#    point data starts at byte 1060) and record total size (Content-Range),
#    ETag, Last-Modified, header point count, creation date and the sha256 of
#    header+VLR bytes 0-1059.
# 4. scripts/mosaic_tls.py make-sources: validate the layout, drop scans that
#    are byte-identical copies (same filename timestamp, point count, size and
#    header digest) of an already kept scan, in site order Snow1, ROV, RS, met,
#    and write sources.tsv. The prefix_sha256 column is filled from the first
#    driver download.
# Usage: bash discover.sh [WORK_DIR]   (default /tmp/autocollect/<id>/discover)
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="arcticdata_mosaic_riegl_vz1000_tls_reflectance_i16"
WORK="${1:-/tmp/autocollect/$DATASET_ID/discover}"
BASE="https://arcticdata.io/data/10.18739/A20863712/mosaic_lidar_archive"
TOOL="$RECIPE_DIR/scripts/mosaic_tls.py"
CURL=(curl --fail --silent --show-error --location --retry 8 --retry-delay 5 --retry-all-errors --max-time 120)

mkdir -p "$WORK/listing" "$WORK/probe"
for site in Snow1 ROV RS met; do
  "${CURL[@]}" -o "$WORK/listing/$site.html" "$BASE/$site/"
  grep -o 'href="[^"?/][^"]*/"' "$WORK/listing/$site.html" | sed 's/^href="//; s/\/"$//' | while read -r proj; do
    "${CURL[@]}" -o "$WORK/listing/${site}__${proj}.html" "$BASE/$site/$proj/lasfiles/" < /dev/null
  done
done

python3 -I "$TOOL" plan --listing-dir "$WORK/listing" > "$WORK/plan.tsv"
while IFS=$'\t' read -r site proj pos _ts _name url; do
  key="${site}__${proj}__ScanPos${pos}"
  [ -s "$WORK/probe/$key.bin" ] && [ "$(stat -c %s "$WORK/probe/$key.bin")" = 2048 ] && continue
  "${CURL[@]}" --range 0-2047 --dump-header "$WORK/probe/$key.headers" -o "$WORK/probe/$key.bin" "$url" < /dev/null
done < "$WORK/plan.tsv"

python3 -I "$TOOL" make-sources --plan "$WORK/plan.tsv" --probe-dir "$WORK/probe" --out "$WORK/sources.tsv"
echo "review $WORK/sources.tsv and copy it to $RECIPE_DIR/sources.tsv"
