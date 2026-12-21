#!/usr/bin/env bash
# Documents how the pinned resource list in manifest.toml was resolved.
# NOT part of the download/build path; run manually only to re-derive the list.
#
# For each month 2009.01 .. 2026.12 it lists
#   https://archive.routeviews.org/route-views6/bgpdata/YYYY.MM/RIBS/
# picks the FIRST rib.YYYYMM01.*.bz2 dated the 1st of the month (lexicographic
# order = time order), and HEADs it for Content-Length.  Months without a
# 1st-of-month dump are reported as MISSING and are skipped, never substituted.
# Output: TSV  month  url  content_length   on stdout.
set -euo pipefail
BASE="https://archive.routeviews.org/route-views6/bgpdata"
UA="openzl-public-datasets-routeviews-rv6-discover/1.0"
START_YEAR="${START_YEAR:-2009}"
END_YEAR="${END_YEAR:-2026}"
for y in $(seq "$START_YEAR" "$END_YEAR"); do
  for mm in 01 02 03 04 05 06 07 08 09 10 11 12; do
    m="$y.$mm"
    listing="$(curl -fsS --max-time 60 --retry 3 --user-agent "$UA" "$BASE/$m/RIBS/" || true)"
    name="$(printf '%s' "$listing" | grep -o "href=\"rib\.${y}${mm}01\.[0-9]\{4\}\.bz2\"" | cut -d'"' -f2 | sort | head -1 || true)"
    if [ -z "$name" ]; then
      printf '%s\tMISSING\t0\n' "$m"
      continue
    fi
    url="$BASE/$m/RIBS/$name"
    len="$(curl -fsSI --max-time 60 --retry 3 --user-agent "$UA" "$url" | tr -d '\r' | awk 'tolower($1)=="content-length:"{print $2}' | tail -1)"
    printf '%s\t%s\t%s\n' "$m" "$url" "${len:-0}"
  done
done
