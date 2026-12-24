#!/usr/bin/env bash
# Documentation / re-pinning helper (not part of the download path).
# For the 1st and 15th of every month 2021-01 .. 2026-12 (144 dates, HRRR v4 era),
# fetch the HRRR CONUS t00z wrfsfcf00 .idx (~9 KB) from the public NODD bucket and
# print a plan row with the byte offset and length of the single 'HGT:cloud top:anl'
# message (length = next idx offset - offset; never hard-coded, offsets drift).
# The sha256 column holds - until a message has been fetched once; it is then pinned
# from the realized download (downloads/<id>/messages.tsv).
# scripts/plan.tsv was produced by this script on 2026-12-24.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE="https://noaa-hrrr-bdp-pds.s3.amazonaws.com"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

printf 'date\toffset\tlength\tsha256\n'
for y in 2021 2022 2023 2024 2025 2026; do
  for m in 01 02 03 04 05 06 07 08 09 10 11 12; do
    for dd in 01 15; do
      ymd="$y$m$dd"
      curl -fsS --retry 5 --retry-delay 5 --max-time 60 -o "$TMP/$ymd.idx" \
        "$BASE/hrrr.$ymd/conus/hrrr.t00z.wrfsfcf00.grib2.idx"
      read -r off len < <(python3 -I "$RECIPE_DIR/scripts/hrrr_grib2.py" pick-idx "$TMP/$ymd.idx" "$ymd")
      printf '%s\t%s\t%s\t-\n' "$ymd" "$off" "$len"
    done
  done
done
