#!/usr/bin/env bash
# Documentation / re-pinning helper (not part of the download path).
# For every day of the pinned grid (every 7th day from 2024-05-16, 52 days, last
# 2025-05-08; all inside the NBM v4.2 operational window), fetch the NBM CONUS core
# t12z f001 .idx (~21 KB) from the public NODD bucket, locate the single message whose
# descriptor is exactly
#   CEIL:cloud ceiling:1 hour fcst:prob <914.5:prob fcst 5/7:probability forecast
# (length = next idx offset - offset), and HEAD the GRIB2 file for its Content-Length
# and S3 ETag. A day whose .idx returns 404 is written as a 'missing' row (dropped,
# never substituted). The sha256 column holds '-' until the message has been fetched
# once (authoring probes or downloads/<id>/messages.tsv of a realized download).
# Usage: bash discover.sh > scripts/plan.tsv
# scripts/plan.tsv was produced by this script on 2026-12-20.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PARSER="$RECIPE_DIR/scripts/nbm_ceil_grib2.py"
BASE="https://noaa-nbm-grib2-pds.s3.amazonaws.com"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

printf 'date\toffset\tlength\tfile_size\tetag\tsha256\n'
for ymd in $(python3 -I "$PARSER" grid); do
  url="$BASE/blend.$ymd/12/core/blend.t12z.core.f001.co.grib2"
  code="$(curl -sS --retry 5 --retry-delay 5 --max-time 60 -o "$TMP/$ymd.idx" -w '%{http_code}' "$url.idx")"
  if [[ "$code" == "404" ]]; then
    printf '%s\tmissing\tmissing\tmissing\tmissing\t-\n' "$ymd"
    echo "missing upstream: $ymd" >&2
    continue
  fi
  [[ "$code" == "200" ]] || { echo "HTTP $code for $ymd idx" >&2; exit 1; }
  read -r off len < <(python3 -I "$PARSER" pick-idx "$TMP/$ymd.idx" "$ymd")
  hdr="$(curl -sS --retry 5 --retry-delay 5 --max-time 60 -I "$url" | tr -d '\r')"
  size="$(awk 'tolower($1)=="content-length:"{print $2}' <<< "$hdr")"
  etag="$(awk 'tolower($1)=="etag:"{print $2}' <<< "$hdr" | tr -d '"')"
  [[ -n "$size" && -n "$etag" ]] || { echo "HEAD failed for $ymd" >&2; exit 1; }
  printf '%s\t%s\t%s\t%s\t%s\t-\n' "$ymd" "$off" "$len" "$size" "$etag"
done
