#!/usr/bin/env bash
# Reproduce scripts/files.tsv: for each selected date (1 April and 1 October,
# 2016-2024) record the CRW v3.1 daily DHW file name, its HTTP Content-Length
# and the MD5 from the official .md5 sidecar.  Metadata only (HEAD requests
# and 61-byte sidecars); the data files are fetched by download.sh.
#
# Usage: bash discover.sh > scripts/files.tsv   (then re-pin FILES_SHA256 in
# scripts/crw_dhw.py)
set -euo pipefail

BASE="https://www.star.nesdis.noaa.gov/pub/socd/mecb/crw/data/5km/v3.1_op/nc/v1.0/daily/dhw"
printf 'date\tfile\tsize\tmd5\n'
for year in 2016 2017 2018 2019 2020 2021 2022 2023 2024; do
  for md in 0401 1001; do
    d="$year$md"
    name="ct5km_dhw_v3.1_$d.nc"
    url="$BASE/$year/$name"
    size="$(curl -fsSIL --max-time 60 "$url" | tr -d '\r' | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
    side="$(curl -fsSL --max-time 60 "$url.md5")"
    md5="$(printf '%s' "$side" | awk '{print $1}')"
    fname="$(printf '%s' "$side" | awk '{print $2}')"
    if [ "$fname" != "$name" ] || ! printf '%s' "$md5" | grep -Eq '^[0-9a-f]{32}$'; then
      echo "bad sidecar for $name: $side" >&2; exit 1
    fi
    case "$size" in ''|*[!0-9]*) echo "no Content-Length for $name" >&2; exit 1 ;; esac
    printf '%s\t%s\t%s\t%s\n' "$d" "$name" "$size" "$md5"
  done
done
