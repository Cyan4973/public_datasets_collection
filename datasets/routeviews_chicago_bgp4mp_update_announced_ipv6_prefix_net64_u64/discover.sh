#!/usr/bin/env bash
# Documentation of how the pinned resource list was resolved (not part of the
# download/build path). For every 00:00 UTC slot on the 1st and the 15th of
# each month in [FIRST_YEAR, LAST_YEAR] (default 2020..2026, 168 slots, the collected window; FIRST_YEAR=2017 reproduces the wider sweep used to decide the start year), HEAD
# the route-views.chicago UPDATES file and print slot, url, HTTP status,
# Content-Length, ETag and Last-Modified as TSV on stdout (sorted by slot).
# Slots that are absent (non-200) or empty (14-byte bzip2 = header + EOS only)
# are skipped by the recipe and declared in manifest [schedule]; they are never
# replaced by another hour, day or collector. For a non-200 slot, the month's
# UPDATES directory listing tells where the collector resumed logging
# (LISTING=1 prints the first file of that day from the listing).
set -euo pipefail
BASE="https://archive.routeviews.org/route-views.chicago/bgpdata"
FIRST_YEAR="${FIRST_YEAR:-2020}"
LAST_YEAR="${LAST_YEAR:-2026}"

if [ "${1:-}" = "--one" ]; then
  y="$2"; m="$3"; d="$4"
  url="$BASE/$y.$m/UPDATES/updates.${y}${m}${d}.0000.bz2"
  hdr="$(curl -sS -I -L --max-time 60 --retry 3 "$url" | tr -d '\r' || true)"
  status="$(printf '%s\n' "$hdr" | awk 'toupper($1) ~ /^HTTP/ {s=$2} END {print s}')"
  len="$(printf '%s\n' "$hdr" | awk 'tolower($1)=="content-length:" {v=$2} END {print v}')"
  etag="$(printf '%s\n' "$hdr" | awk 'tolower($1)=="etag:" {v=$2} END {gsub("\"","",v); gsub(/^W\//,"",v); print v}')"
  lm="$(printf '%s\n' "$hdr" | sed -n 's/^[Ll]ast-[Mm]odified: *//p' | tail -1)"
  extra=""
  if [ "$status" != "200" ] && [ "${LISTING:-0}" = "1" ]; then
    extra="$(curl -sS --max-time 120 "$BASE/$y.$m/UPDATES/" | grep -o "updates\.${y}${m}${d}\.[0-9]\{4\}\.bz2" | sort -u | head -1 || true)"
  fi
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "${y}${m}${d}" "$url" "$status" "$len" "$etag" "$lm" "$extra"
  exit 0
fi

printf 'slot\turl\tstatus\tcontent_length\tetag\tlast_modified\tfirst_file_that_day_if_missing\n'
for y in $(seq "$FIRST_YEAR" "$LAST_YEAR"); do
  for m in 01 02 03 04 05 06 07 08 09 10 11 12; do
    for d in 01 15; do echo "$y $m $d"; done
  done
done | xargs -P 8 -n 3 bash "$0" --one | sort
