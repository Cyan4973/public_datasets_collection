#!/usr/bin/env bash
# Documentation / re-pinning helper (not part of the download path).
# For every 8th day from 2024-06-01 to 2026-11-30 (115 grid days), list the day's
# YKUZ98 keys under s3://noaa-ndfd-pds/wmo/waveh/YYYY/MM/DD/ (S3 ListObjectsV2
# returns keys in lexicographic = issuance-time order), take the FIRST YKUZ98 file
# of the day whose first bulletin is YKUB01 (if a grid day has none, e.g. an
# upstream outage, step forward by at most 2 days), range-GET its first 1 KB, assert the WMO framing (YKUZ98 KWBN +
# YKUB01 KWBN) and the pinned GRIB2 layout of sections 1-6, and print a
# sources.tsv row: date, key, prefix_len (80-byte WMO/AWIPS prefix + the first
# GRIB2 message, from section 0), sha256 ('-' until fetched once; then pinned from
# downloads/<id>/bulletins.tsv).
# scripts/sources.tsv was produced by this script on 2026-12-20.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE="https://noaa-ndfd-pds.s3.amazonaws.com"
PARSER="$RECIPE_DIR/scripts/ndfd_grib2.py"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

printf 'date\tkey\tprefix_len\tsha256\n'
k=0
while :; do
  grid="$(date -u -d "2024-06-01 + $((8 * k)) day" +%F)"
  [[ "$grid" < "2026-12-01" ]] || break
  k=$((k + 1))
  found=""
  for shift in 0 1 2; do
  d="$(date -u -d "$grid + $shift day" +%F)"
  ymd="${d//-/}"
  y="${ymd:0:4}"; m="${ymd:4:2}"; dd="${ymd:6:2}"
  curl -fsS --retry 5 --retry-delay 5 --max-time 60 -o "$TMP/list.xml" \
    "$BASE/?list-type=2&prefix=wmo/waveh/$y/$m/$dd/YKUZ98_KWBN_"
  grep -o '<Key>[^<]*</Key>' "$TMP/list.xml" | sed -e 's/<Key>//' -e 's/<\/Key>//' > "$TMP/keys.txt" || true
  [[ -s "$TMP/keys.txt" ]] || { echo "$ymd: no YKUZ98 key" >&2; continue; }
  # First key of the day whose first bulletin is YKUB01 with the pinned layout
  # (a few files, e.g. after an outage, begin with a later bulletin such as YKUB05).
  tries=0
  while read -r key; do
    tries=$((tries + 1))
    [[ $tries -le 8 ]] || break
    curl -fsS --retry 5 --retry-delay 5 --max-time 60 -r 0-1023 -o "$TMP/hdr.bin" "$BASE/$key"
    if out="$(python3 -I "$PARSER" header "$TMP/hdr.bin" "$ymd" 2> "$TMP/err")"; then
      read -r plen glen ref fmin tmpl <<< "$out"
      found="$key"
      break
    fi
    echo "$ymd skip $key: $(cat "$TMP/err")" >&2
  done < "$TMP/keys.txt"
  if [[ -n "$found" ]]; then
    echo "$ymd $found prefix_len=$plen ref=$ref fmin=$fmin drs=$tmpl grid=$grid shift=$shift" >&2
    printf '%s\t%s\t%s\t-\n' "$ymd" "$found" "$plen"
    break
  fi
  echo "$ymd: no usable YKUZ98/YKUB01 key, trying next day" >&2
  done
  [[ -n "$found" ]] || { echo "no usable key within 2 days of $grid" >&2; exit 1; }
done
