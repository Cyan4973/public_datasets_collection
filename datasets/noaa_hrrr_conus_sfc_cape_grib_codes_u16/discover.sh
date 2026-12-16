#!/usr/bin/env bash
# Documentation / re-pinning helper (not part of the download path).
# For every day 2024-06-01 .. 2024-08-31, fetch the HRRR CONUS t21z wrfsfcf00 .idx
# (~12 KB) from the public NODD bucket and print a plan row with the byte offset and
# length of the single 'CAPE:surface:anl' message (length = next idx offset - offset).
# The sha256 column holds - until the messages have been fetched once; it is then
# pinned from the realized download (downloads/<id>/messages.tsv).
# scripts/plan.tsv was produced by this script on 2026-12-16 (all 92 days present,
# CAPE always message 105 of 170, followed by CIN:surface:anl).
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE="https://noaa-hrrr-bdp-pds.s3.amazonaws.com"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

printf 'date\toffset\tlength\tsha256\n'
d="2024-06-01"
while [[ "$d" < "2024-09-01" ]]; do
  ymd="${d//-/}"
  curl -fsS --retry 5 --retry-delay 5 --max-time 60 -o "$TMP/$ymd.idx" \
    "$BASE/hrrr.$ymd/conus/hrrr.t21z.wrfsfcf00.grib2.idx"
  read -r off len < <(python3 -I "$RECIPE_DIR/scripts/hrrr_grib2.py" pick-idx "$TMP/$ymd.idx" "$ymd")
  printf '%s\t%s\t%s\t-\n' "$ymd" "$off" "$len"
  d="$(date -u -d "$d + 1 day" +%F)"
done
