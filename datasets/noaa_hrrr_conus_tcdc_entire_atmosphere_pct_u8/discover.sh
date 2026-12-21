#!/usr/bin/env bash
# Documentation / re-pinning helper (not part of the download path).
# For every day of the pinned grid (every 4th day from 2024-01-01, 92 days, last
# 2024-12-30), fetch the HRRR CONUS t18z wrfsfcf00 .idx (~9 KB) from the public NODD
# bucket and print a plan row with the byte offset and length of the single
# 'TCDC:entire atmosphere:anl' message (matched by exact variable/level/forecast strings,
# length = next idx offset - offset). A day whose .idx returns HTTP 404 is printed as a
# 'missing' row (dropped, never substituted). The sha256 column holds '-' until the
# message has been fetched once; it is then pinned from a probe or the realized download
# (downloads/<id>/messages.tsv).
# scripts/plan.tsv was produced by this script on 2026-12-20.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PARSER="$RECIPE_DIR/scripts/hrrr_tcdc_grib2.py"
BASE="https://noaa-hrrr-bdp-pds.s3.amazonaws.com"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

printf 'date\toffset\tlength\tsha256\n'
for ymd in $(python3 -I -c 'import sys; sys.path.insert(0, sys.argv[1]); import hrrr_tcdc_grib2 as h; print(" ".join(h.date_grid()))' "$RECIPE_DIR/scripts"); do
  code="$(curl -sS --retry 5 --retry-delay 5 --max-time 60 -o "$TMP/$ymd.idx" -w '%{http_code}' \
    "$BASE/hrrr.$ymd/conus/hrrr.t18z.wrfsfcf00.grib2.idx")"
  if [[ "$code" == "404" ]]; then
    printf '%s\tmissing\tmissing\t-\n' "$ymd"
    echo "missing upstream: $ymd" >&2
    continue
  fi
  [[ "$code" == "200" ]] || { echo "HTTP $code for $ymd" >&2; exit 1; }
  read -r off len < <(python3 -I "$PARSER" pick-idx "$TMP/$ymd.idx" "$ymd")
  printf '%s\t%s\t%s\t-\n' "$ymd" "$off" "$len"
done
