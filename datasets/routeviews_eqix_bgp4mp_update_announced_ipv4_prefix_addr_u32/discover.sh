#!/usr/bin/env bash
# Documentation of how the pinned resource list was resolved (not part of the
# download/build path). For every 00:00 UTC slot on the 1st and the 15th of
# each month 2020-01 .. 2026-12 (168 slots), HEAD the route-views.eqix UPDATES
# file and print slot, url, HTTP status, Content-Length, ETag and
# Last-Modified as TSV on stdout. Missing slots (non-200) are printed with
# their status and must be skipped, never replaced by another hour, day or
# collector (a fixed slot keeps the samples homogeneous).
set -euo pipefail
BASE="https://archive.routeviews.org/route-views.eqix/bgpdata"
printf 'slot\turl\tstatus\tcontent_length\tetag\tlast_modified\n'
for y in 2020 2021 2022 2023 2024 2025 2026; do
  for m in 01 02 03 04 05 06 07 08 09 10 11 12; do
    for d in 01 15; do
      url="$BASE/$y.$m/UPDATES/updates.${y}${m}${d}.0000.bz2"
      hdr="$(curl -sS -I -L --max-time 60 --retry 3 "$url" || true)"
      status="$(printf '%s' "$hdr" | awk 'toupper($1) ~ /^HTTP/ {s=$2} END {print s}')"
      len="$(printf '%s' "$hdr" | awk 'tolower($1)=="content-length:" {v=$2} END {gsub("\r","",v); print v}')"
      etag="$(printf '%s' "$hdr" | awk 'tolower($1)=="etag:" {v=$2} END {gsub("\r","",v); gsub("\"","",v); print v}')"
      lm="$(printf '%s' "$hdr" | sed -n 's/^[Ll]ast-[Mm]odified: *//p' | tail -1 | tr -d '\r')"
      printf '%s\t%s\t%s\t%s\t%s\t%s\n' "${y}${m}${d}.0000" "$url" "$status" "$len" "$etag" "$lm"
    done
  done
done
