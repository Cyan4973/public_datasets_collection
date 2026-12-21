#!/usr/bin/env bash
# Reproduce scripts/files.tsv: for each selected date (every 20th day from
# 2024-01-01: 36 dates, 2024-01-01 .. 2025-12-01, a fixed calendar grid chosen
# before looking at any content) record the CRW v3.1 daily BAA5 (Bleaching
# Alert Area, eight categories) file name, its HTTP Content-Length and the MD5
# from the official .md5 sidecar.  Metadata only (HEAD requests and 61-byte
# sidecars); the data files are fetched by download.sh.
#
# Usage: bash discover.sh > scripts/files.tsv   (then re-pin INVENTORY_SHA256 in
# scripts/crw_baa5.py)
set -euo pipefail

BASE="https://www.star.nesdis.noaa.gov/pub/socd/mecb/crw/data/5km/v3.1_op/nc/v1.0/daily/baa5"
printf 'date\tfile\tsize\tmd5\n'
# Official .md5 sidecars exist only from 2023-12-04 onward, hence the 2024 start.
for k in $(seq 0 35); do
    d="$(date -u -d "2024-01-01 +$((20 * k)) days" +%Y%m%d)"
    year="${d:0:4}"
    name="ct5km_baa5_v3.1_$d.nc"
    url="$BASE/$year/$name"
    size="$(curl -fsSIL --retry 6 --retry-delay 5 --retry-all-errors --max-time 60 "$url" | tr -d '\r' | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
    side="$(curl -fsSL --retry 6 --retry-delay 5 --retry-all-errors --max-time 60 "$url.md5")"
    md5="$(printf '%s' "$side" | awk '{print $1}')"
    fname="$(printf '%s' "$side" | awk '{print $2}')"
    if [ "$fname" != "$name" ] || ! printf '%s' "$md5" | grep -Eq '^[0-9a-f]{32}$'; then
      echo "bad sidecar for $name: $side" >&2; exit 1
    fi
    case "$size" in ''|*[!0-9]*) echo "no Content-Length for $name" >&2; exit 1 ;; esac
    printf '%s\t%s\t%s\t%s\n' "$d" "$name" "$size" "$md5"
done
